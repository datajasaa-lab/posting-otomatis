#!/usr/bin/env python3
"""Membuat paket konten harian: topik, caption, teks Threads, dan gambar carousel.

Mode DEMO (DEMO=1) memakai contoh isi tanpa memanggil Gemini, untuk menguji gambar.
"""
import datetime
import json
import os
import pathlib
import re
import shutil
import sys
import time

import requests
from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent.parent
TODAY = datetime.date.today().isoformat()
IMG_DIR = ROOT / "images" / TODAY
OUT_DIR = ROOT / "out"
HISTORY = ROOT / "data" / "history.json"
GRAPH = os.environ.get("GRAPH_VERSION", "v27.0")

BRAND = "Jasa Data"
HANDLE = "@datajasaa"
LINK = "fastwork.id/user/yogibima"
W, H = 1080, 1350

BG = (11, 36, 71)
ACCENT = (25, 167, 206)
SOFT = (165, 215, 232)
WHITE = (255, 255, 255)

SECRETS = [os.environ.get(k) for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "IG_ACCESS_TOKEN", "THREADS_ACCESS_TOKEN")]


def scrub(text):
    """Sembunyikan token/kunci dari teks sebelum dicetak ke log."""
    text = str(text)
    for s in SECRETS:
        if s:
            text = text.replace(s, "***")
    return text


# ---------------------------------------------------------------- insight

def get_json(url, **params):
    r = requests.get(url, params=params, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(scrub(f"HTTP {r.status_code}: {r.text[:300]}"))
    return r.json()


def ig_performance():
    token, uid = os.environ.get("IG_ACCESS_TOKEN"), os.environ.get("IG_USER_ID")
    if not (token and uid):
        return []
    rows = []
    try:
        media = get_json(
            f"https://graph.facebook.com/{GRAPH}/{uid}/media",
            fields="id,caption,like_count,comments_count,timestamp",
            limit=12,
            access_token=token,
        ).get("data", [])
    except Exception as e:  # noqa: BLE001
        print("Info: data Instagram tidak terbaca:", scrub(e))
        return []
    for m in media:
        row = {
            "platform": "instagram",
            "teks": (m.get("caption") or "")[:90],
            "like": m.get("like_count"),
            "komentar": m.get("comments_count"),
        }
        try:
            ins = get_json(
                f"https://graph.facebook.com/{GRAPH}/{m['id']}/insights",
                metric="reach,saved,shares",
                access_token=token,
            ).get("data", [])
            for i in ins:
                row[i["name"]] = (i.get("values") or [{}])[0].get("value")
        except Exception:  # noqa: BLE001
            pass
        rows.append(row)
    return rows


def threads_performance():
    token, uid = os.environ.get("THREADS_ACCESS_TOKEN"), os.environ.get("THREADS_USER_ID")
    if not (token and uid):
        return []
    rows = []
    try:
        posts = get_json(
            f"https://graph.threads.net/v1.0/{uid}/threads",
            fields="id,text,timestamp",
            limit=12,
            access_token=token,
        ).get("data", [])
    except Exception as e:  # noqa: BLE001
        print("Info: data Threads tidak terbaca:", scrub(e))
        return []
    for p in posts:
        row = {"platform": "threads", "teks": (p.get("text") or "")[:90]}
        try:
            ins = get_json(
                f"https://graph.threads.net/v1.0/{p['id']}/insights",
                metric="views,likes,replies",
                access_token=token,
            ).get("data", [])
            for i in ins:
                row[i["name"]] = (i.get("values") or [{}])[0].get("value")
        except Exception:  # noqa: BLE001
            pass
        rows.append(row)
    return rows


# ---------------------------------------------------------------- riwayat

def load_history():
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


TOPIK_THREADS = ["Skripsi", "Tesis", "Disertasi", "Statistik", "SmartPLS", "Penelitian", "Kuliah", "Karier"]

# Tema per hari (0=Senin ... 6=Minggu). Tiap daftar digilir per minggu.
TEMA = {
    0: ["tips Bab 3: desain dan pendekatan penelitian", "tips Bab 3: populasi, sampel, dan teknik sampling"],
    1: ["tips skripsi: judul, rumusan masalah, dan bimbingan", "tips Bab 3: instrumen dan definisi operasional"],
    2: ["analisis data: statistik, regresi, dan penulisan hasil"],
    3: ["analisis data: outer dan inner model PLS-SEM"],
    4: ["CV: kesalahan umum dan cara memperbaikinya", "CV fresh graduate: menulis pengalaman organisasi dan magang",
        "portofolio: memilih dan menyajikan karya"],
    5: ["tips tesis: research gap, kerangka teori, dan hipotesis", "cara membaca hasil SmartPLS untuk bab pembahasan"],
    6: ["tips disertasi: novelty, manajemen waktu, dan publikasi"],
}

AJAKAN_IKUTI = f"Ikuti {HANDLE} untuk tips skripsi, PLS-SEM, dan CV."


def tema_hari(tanggal):
    pilihan = TEMA[tanggal.weekday()]
    return pilihan[tanggal.isocalendar()[1] % len(pilihan)]


def save_history(history, topik):
    """Catat topik hari ini supaya tidak diulang, termasuk saat dry-run."""
    entry = next((h for h in history if h.get("tanggal") == TODAY), None)
    if entry and (entry.get("ig_id") or entry.get("threads_id")):
        return  # sudah tayang: riwayat hari ini jangan diubah
    if entry:
        entry["topik"] = topik
    else:
        history.append({"tanggal": TODAY, "topik": topik})
    HISTORY.parent.mkdir(exist_ok=True)
    HISTORY.write_text(json.dumps(history[-120:], ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- Gemini

PROMPT = """Kamu penulis konten media sosial untuk "Jasa Data", jasa pendampingan analisis data
(PLS-SEM, SmartPLS, statistik) bagi mahasiswa S1/S2/S3 dan peneliti, serta cek dan perbaikan
CV/portofolio bagi pencari kerja di Indonesia.

Tugas: buat SATU paket konten untuk hari ini, berisi carousel Instagram dan satu posting Threads.

Aturan isi:
- judul_cover berupa masalah nyata atau pertanyaan yang sering dialami pembaca.
- Jika tema tentang CV atau portofolio: tujukan untuk pencari kerja, ajakan menawarkan cek CV,
  topic_tag "Karier", dan jangan menjanjikan diterima kerja.
- Bahasa Indonesia yang santai tapi profesional. Jelaskan istilah teknis dengan singkat.
- Fakta statistik harus akurat dan konservatif. Jangan mengarang angka, studi, atau statistik.
  Kalau menyebut ambang batas, pakai yang umum dan sebut sebagai "pedoman umum"
  (contoh: loading factor >= 0,7; AVE >= 0,5; CR dan Cronbach's alpha >= 0,7; HTMT < 0,9; VIF < 5).
- Jangan menjanjikan lulus, sidang, atau publikasi. Jangan menawarkan menulis skripsi/tesis orang lain.
  Posisikan layanan sebagai pendampingan analisis dan pemahaman hasil.
- Hindari politik, SARA, dan topik sensitif. Jangan memakai emoji.
- Satu slide = satu ide. Kalimat pendek.
- Pilih topik berdasarkan data performa di bawah (topik yang paling banyak jangkauan, simpan, atau
  interaksi). Kalau data kosong, pilih topik dasar yang sering membingungkan mahasiswa.
- Jangan mengulang topik yang sudah dipakai.
- Tema hari ini: {tema}. Topik harus berada dalam tema ini.
- Konten boleh berupa tips penulisan skripsi, tesis, dan disertasi, tidak harus soal statistik.
  Ingatkan bahwa format mengikuti pedoman kampus dan arahan pembimbing bila relevan.
- Untuk R-square pakai pedoman Hair dkk. (0,25 lemah; 0,50 moderat; 0,75 kuat). Jangan menyarankan GoF.
- Penulisnya SATU orang (usaha mandiri). Pakai kata "saya". Jangan memakai "kami", "tim kami", "ahli kami", atau kesan ada perusahaan besar.
- Jangan menjanjikan hasil: hindari kata "pasti", "dijamin", "lolos", "mulus", dan sejenisnya.
- Kalimat "link di bio" cukup SEKALI, di akhir caption Instagram.
- Isi caption Instagram jangan menyalin semua isi slide. Beri satu sudut pandang atau penjelasan pelengkap.
- Teks Threads harus berdiri sendiri dan langsung berguna: berisi satu tips atau satu fakta konkret, bukan sekadar ajakan.
- Jangan membuat pernyataan teknis yang disederhanakan berlebihan. Kalau ragu soal sebuah aturan statistik, sebut sebagai "umumnya" atau "tergantung konteks".

Data performa postingan terakhir (bisa kosong untuk akun baru):
{performa}

Topik yang sudah dipakai:
{riwayat}

Keluaran: HANYA JSON valid dengan kunci berikut, tanpa teks lain.
{{
  "topik": "topik singkat",
  "judul_cover": "maks 70 karakter, kuat dan jelas",
  "subjudul_cover": "maks 110 karakter",
  "slides": [{{"judul": "maks 50 karakter", "isi": "maks 230 karakter"}}],
  "ajakan": "satu kalimat ajakan konsultasi, maks 120 karakter",
  "caption_ig": "caption 400-900 karakter, paragraf pendek, akhiri dengan ajakan dan 'link di bio'",
  "hashtag": ["5 sampai 8 hashtag relevan tanpa spasi"],
  "teks_threads": "posting Threads maks 380 karakter, gaya percakapan, boleh diakhiri pertanyaan",
  "topic_tag": "satu topik Threads yang paling relevan, pilih tepat satu dari: Skripsi, Tesis, Disertasi, Statistik, SmartPLS, Penelitian, Kuliah, Karier"
}}
Jumlah "slides" harus 4 atau 5."""


GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
SKIP_WORDS = ("image", "tts", "embed", "live", "audio", "vision", "robotics", "computer", "aqa", "imagen", "veo")


def try_model(model, key, body, attempts):
    """Coba satu model. Kembalikan (hasil, alasan_gagal)."""
    last = "tidak diketahui"
    for attempt in range(attempts):
        try:
            r = requests.post(
                f"{GEMINI_BASE}/models/{model}:generateContent",
                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                json=body,
                timeout=120,
            )
        except requests.RequestException as e:
            last = scrub(f"koneksi gagal: {e}")
            time.sleep(10)
            continue
        if r.status_code in (429, 500, 502, 503, 504):
            last = f"HTTP {r.status_code} (layanan sibuk atau batas penggunaan)"
            time.sleep(10 * (attempt + 1))
            continue
        if r.status_code >= 400:
            return None, scrub(f"HTTP {r.status_code}: {r.text[:200]}")
        try:
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
            return json.loads(text), None
        except (KeyError, IndexError, ValueError) as e:
            last = f"respons tidak terbaca: {e}"
            time.sleep(5)
    return None, last


def list_models(key):
    try:
        r = requests.get(f"{GEMINI_BASE}/models", headers={"x-goog-api-key": key},
                         params={"pageSize": 100}, timeout=30)
        names = []
        for m in r.json().get("models", []):
            if "generateContent" in m.get("supportedGenerationMethods", []):
                n = m["name"].split("/", 1)[-1]
                if not any(w in n for w in SKIP_WORDS):
                    names.append(n)
        return names
    except Exception:  # noqa: BLE001
        return []


def call_gemini(prompt):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    primary = os.environ.get("GEMINI_MODEL") or "gemini-4-hydrogen"
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.8},
    }
    result, why = try_model(primary, key, body, attempts=3)
    if result:
        print("Model dipakai:", primary)
        return result
    print(f"Model '{primary}' gagal: {why}")

    names = list_models(key)
    print("Model yang tersedia di akun ini:", ", ".join(names) if names else "(daftar tidak terbaca)")
    for model in [n for n in names if n != primary][:2]:
        result, why = try_model(model, key, body, attempts=1)
        if result:
            print("Model cadangan dipakai:", model)
            return result
        print(f"Model cadangan '{model}' gagal: {why}")
    print("Semua model Gemini gagal. Daftar model ada di atas; isi variabel GEMINI_MODEL kalau ingin memilih sendiri.")
    return None


GROQ_BASE = "https://api.groq.com/openai/v1"
GROQ_SKIP = ("whisper", "tts", "guard", "embed", "orpheus", "playai", "safeguard", "moderation")
GROQ_PREFER = ("gpt-oss-120b", "llama-3.3", "llama-4", "qwen", "kimi", "gpt-oss-20b", "llama-3.1")


def groq_try(model, key, prompt, attempts):
    """Coba satu model Groq. Kembalikan (hasil, alasan_gagal)."""
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "Kamu hanya menjawab dengan JSON valid, tanpa teks lain."},
            {"role": "user", "content": prompt},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.8,
    }
    last = "tidak diketahui"
    for attempt in range(attempts):
        try:
            r = requests.post(
                f"{GROQ_BASE}/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=body,
                timeout=90,
            )
        except requests.RequestException as e:
            last = scrub(f"koneksi gagal: {e}")
            time.sleep(10)
            continue
        if r.status_code in (429, 500, 502, 503, 504):
            last = f"HTTP {r.status_code} (batas penggunaan atau layanan sibuk)"
            try:
                wait = min(int(float(r.headers.get("retry-after", 15))), 60)
            except ValueError:
                wait = 15
            time.sleep(max(wait, 10))
            continue
        if r.status_code >= 400:
            return None, scrub(f"HTTP {r.status_code}: {r.text[:200]}")
        try:
            text = r.json()["choices"][0]["message"]["content"]
            text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
            return json.loads(text), None
        except (KeyError, IndexError, ValueError) as e:
            last = f"respons tidak terbaca: {e}"
            time.sleep(5)
    return None, last


def groq_models(key):
    try:
        r = requests.get(f"{GROQ_BASE}/models", headers={"Authorization": f"Bearer {key}"}, timeout=30)
        ids = [m["id"] for m in r.json().get("data", []) if m.get("active", True)]
    except Exception:  # noqa: BLE001
        return []
    ids = [i for i in ids if not any(w in i.lower() for w in GROQ_SKIP)]

    def rank(i):
        for n, w in enumerate(GROQ_PREFER):
            if w in i.lower():
                return n
        return len(GROQ_PREFER)

    return sorted(ids, key=rank)


def call_groq(prompt):
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        return None
    primary = os.environ.get("GROQ_MODEL") or "openai/gpt-oss-120b"
    result, why = groq_try(primary, key, prompt, attempts=2)
    if result:
        print("Model dipakai (Groq):", primary)
        return result
    print(f"Groq model '{primary}' gagal: {why}")

    names = groq_models(key)
    print("Model Groq yang tersedia di akun ini:", ", ".join(names) if names else "(daftar tidak terbaca)")
    for model in [n for n in names if n != primary][:4]:
        result, why = groq_try(model, key, prompt, attempts=2)
        if result:
            print("Model cadangan Groq dipakai:", model)
            return result
        print(f"Groq model cadangan '{model}' gagal: {why}")
    return None


def call_llm(prompt):
    """Coba penyedia AI sesuai urutan."""
    # Bila kunci Groq ada, Groq dicoba lebih dulu (lebih cepat dan stabil).
    # Isi variabel LLM_PROVIDER=gemini untuk mengutamakan Gemini.
    order = [call_groq, call_gemini]
    if (os.environ.get("LLM_PROVIDER") or "").strip().lower() == "gemini":
        order.reverse()
    if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GROQ_API_KEY")):
        sys.exit("Belum ada kunci AI. Isi GEMINI_API_KEY atau GROQ_API_KEY di GitHub Secrets.")
    for fn in order:
        result = fn(prompt)
        if result:
            return result
    sys.exit("Semua penyedia AI gagal. Baca pesan di atas, lalu coba jalankan ulang beberapa menit lagi.")


DEMO = {
    "topik": "Loading factor dalam PLS-SEM",
    "judul_cover": "Loading factor di bawah 0,7: dibuang atau dipertahankan?",
    "subjudul_cover": "Panduan singkat membaca hasil uji validitas indikator di SmartPLS",
    "slides": [
        {"judul": "Apa itu loading factor", "isi": "Loading factor menunjukkan seberapa kuat sebuah indikator mewakili konstruknya."},
        {"judul": "Pedoman umum 0,7", "isi": "Indikator dengan loading di atas 0,7 umumnya dianggap baik. Nilai di bawahnya perlu dilihat lebih dulu."},
        {"judul": "Jangan langsung dibuang", "isi": "Lihat dampaknya ke AVE dan composite reliability. Kadang indikator pada 0,5 sampai 0,7 masih layak dipertahankan."},
        {"judul": "Tulis alasanmu", "isi": "Apa pun keputusanmu, jelaskan di metodologi dengan dasar teori dan hasil pengujian."},
    ],
    "ajakan": "Bingung membaca hasil SmartPLS? Konsultasikan analisismu.",
    "caption_ig": "Loading factor di bawah 0,7 sering bikin panik. Padahal keputusannya tidak sesederhana buang atau simpan.\n\nGeser untuk melihat cara menimbangnya.\n\nButuh pendampingan membaca hasil SmartPLS? Link di bio.",
    "hashtag": ["#plssem", "#smartpls", "#statistik", "#skripsi", "#tesis", "#analisisdata"],
    "topic_tag": "SmartPLS",
    "teks_threads": "Loading factor 0,6 di SmartPLS: dibuang atau dipertahankan? Cek dulu dampaknya ke AVE dan composite reliability sebelum memutuskan. Kamu biasanya ambil keputusan yang mana?",
}


# ---------------------------------------------------------------- normalisasi

def cut(text, n):
    text = " ".join(str(text or "").split())
    if len(text) <= n:
        return text
    return text[: n - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def normalize(d):
    slides = []
    for s in (d.get("slides") or [])[:5]:
        judul, isi = cut(s.get("judul"), 60), cut(s.get("isi"), 260)
        if judul and isi:
            slides.append({"judul": judul, "isi": isi})
    if len(slides) < 3:
        sys.exit("Isi slide dari Gemini terlalu sedikit. Coba jalankan ulang.")
    tags = []
    for t in d.get("hashtag") or []:
        t = "#" + re.sub(r"[^0-9A-Za-z_]", "", str(t))
        if len(t) > 1 and t not in tags:
            tags.append(t)
    caption = (d.get("caption_ig") or "").strip()
    if tags:
        caption += "\n\n" + " ".join(tags[:8])
    threads = cut(d.get("teks_threads"), 380)
    link_line = f"\n\n{AJAKAN_IKUTI}\nKonsultasi: https://{LINK}"
    tag = str(d.get("topic_tag") or "").strip().lstrip("#")
    tag = next((t for t in TOPIK_THREADS if t.lower() == tag.lower()), "Skripsi")
    return {
        "topic_tag": tag,
        "topik": cut(d.get("topik"), 100) or "Topik harian",
        "judul_cover": cut(d.get("judul_cover"), 90),
        "subjudul_cover": cut(d.get("subjudul_cover"), 130),
        "slides": slides,
        "ajakan": cut(d.get("ajakan"), 140) or "Butuh bantuan? Konsultasikan dulu.",
        "caption_ig": caption[:2150],
        "teks_threads": (threads + link_line)[:500],
    }


# ---------------------------------------------------------------- gambar

def font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    print("Peringatan: font tidak ditemukan, memakai font bawaan.")
    return ImageFont.load_default()


def wrap(draw, text, fnt, max_w):
    lines = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split():
            trial = (cur + " " + word).strip()
            if draw.textlength(trial, font=fnt) <= max_w:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = word
        lines.append(cur)
    return lines


def draw_block(draw, text, x, y, max_w, max_h, start, minimum, color, bold=False, spacing=1.3):
    size = start
    while True:
        fnt = font(size, bold)
        lines = wrap(draw, text, fnt, max_w)
        height = int(len(lines) * size * spacing)
        if height <= max_h or size <= minimum:
            break
        size -= 2
    for i, line in enumerate(lines):
        draw.text((x, y + int(i * size * spacing)), line, font=fnt, fill=color)
    return y + int(len(lines) * size * spacing)


def base(index, total):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 14], fill=ACCENT)
    d.text((80, H - 90), f"{BRAND}  |  {HANDLE}", font=font(30), fill=SOFT)
    tw = d.textlength(f"{index}/{total}", font=font(30))
    d.text((W - 80 - tw, H - 90), f"{index}/{total}", font=font(30), fill=SOFT)
    return img, d


def render(content):
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    slides = content["slides"]
    total = len(slides) + 2
    paths = []

    img, d = base(1, total)
    d.text((80, 150), "PANDUAN SINGKAT", font=font(34, True), fill=ACCENT)
    y = draw_block(d, content["judul_cover"], 80, 260, W - 160, 560, 84, 52, WHITE, bold=True, spacing=1.2)
    draw_block(d, content["subjudul_cover"], 80, y + 40, W - 160, 260, 44, 30, SOFT)
    d.text((80, H - 200), "Geser untuk membaca  →", font=font(36, True), fill=ACCENT)
    paths.append(save(img, 1))

    for i, s in enumerate(slides, start=1):
        img, d = base(i + 1, total)
        d.ellipse([80, 150, 180, 250], fill=ACCENT)
        num = str(i)
        nw = d.textlength(num, font=font(56, True))
        d.text((130 - nw / 2, 168), num, font=font(56, True), fill=BG)
        y = draw_block(d, s["judul"], 80, 300, W - 160, 300, 62, 40, ACCENT, bold=True, spacing=1.2)
        draw_block(d, s["isi"], 80, y + 50, W - 160, 620, 48, 32, WHITE)
        paths.append(save(img, i + 1))

    img, d = base(total, total)
    y = draw_block(d, ("Mau CV kamu dicek?" if content["topic_tag"] == "Karier"
                      else "Butuh pendampingan analisis data?"), 80, 200, W - 160, 200, 52, 40, WHITE, bold=True, spacing=1.2)
    y = draw_block(d, content["ajakan"], 80, y + 60, W - 160, 300, 44, 30, SOFT)
    d.rounded_rectangle([80, y + 60, W - 80, y + 200], radius=24, fill=ACCENT)
    label = "Konsultasi: klik link di bio"
    fnt = font(40, True)
    lw = d.textlength(label, font=fnt)
    d.text(((W - lw) / 2, y + 100), label, font=fnt, fill=BG)
    paths.append(save(img, total))
    return paths


def save(img, n):
    p = IMG_DIR / f"slide_{n:02d}.jpg"
    img.save(p, "JPEG", quality=90)
    return p


# ---------------------------------------------------------------- utama

def cleanup_old(days=10):
    base_dir = ROOT / "images"
    if not base_dir.exists():
        return
    limit = datetime.date.today() - datetime.timedelta(days=days)
    for d in base_dir.iterdir():
        try:
            if d.is_dir() and datetime.date.fromisoformat(d.name) < limit:
                shutil.rmtree(d)
        except ValueError:
            continue


def main():
    cleanup_old()
    history = load_history()
    if os.environ.get("DEMO") == "1":
        raw = DEMO
    else:
        perf = ig_performance() + threads_performance()
        perf_text = json.dumps(perf, ensure_ascii=False) if perf else "(belum ada data)"
        used = [h.get("topik", "") for h in history[-30:]]
        prompt = PROMPT.format(performa=perf_text, riwayat="; ".join(used) or "(belum ada)",
                               tema=tema_hari(datetime.date.today()))
        raw = call_llm(prompt)
        if datetime.date.today().weekday() == 4:
            raw["topic_tag"] = "Karier"

    content = normalize(raw)
    paths = render(content)
    rel = [str(p.relative_to(ROOT)).replace(os.sep, "/") for p in paths]

    OUT_DIR.mkdir(exist_ok=True)
    content["gambar"] = rel
    content["tanggal"] = TODAY
    (OUT_DIR / "content.json").write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")

    if os.environ.get("DEMO") != "1":
        save_history(history, content["topik"])
    print("Topik hari ini:", content["topik"])
    print("--- Caption Instagram ---")
    print(content["caption_ig"])
    print("--- Teks Threads ---")
    print(content["teks_threads"])
    print("Gambar:", ", ".join(rel))


if __name__ == "__main__":
    main()
