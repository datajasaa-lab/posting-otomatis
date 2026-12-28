#!/usr/bin/env python3
"""Memposting carousel ke Instagram dan Threads dari out/content.json.

Dijalankan setelah gambar di-commit, karena kedua platform mengambil gambar lewat URL publik.
"""
import datetime
import json
import os
import pathlib
import sys
import time

import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONTENT = ROOT / "out" / "content.json"
HISTORY = ROOT / "data" / "history.json"
GRAPH = os.environ.get("GRAPH_VERSION", "v27.0")
TODAY = datetime.date.today().isoformat()

IG_TOKEN = os.environ.get("IG_ACCESS_TOKEN", "")
IG_ID = os.environ.get("IG_USER_ID", "")
TH_TOKEN = os.environ.get("THREADS_ACCESS_TOKEN", "")
TH_ID = os.environ.get("THREADS_USER_ID", "")
REPO = os.environ.get("GITHUB_REPOSITORY", "")
BRANCH = os.environ.get("BRANCH", "main")


def scrub(text):
    text = str(text)
    for s in (IG_TOKEN, TH_TOKEN):
        if s:
            text = text.replace(s, "***")
    return text


def api(method, url, **kw):
    r = requests.request(method, url, timeout=60, **kw)
    if r.status_code >= 400:
        raise RuntimeError(scrub(f"HTTP {r.status_code} dari {url.split('?')[0]}: {r.text[:400]}"))
    return r.json()


def load_history():
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


def raw_url(path):
    return f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/{path}"


def wait_url(url, tries=24):
    for _ in range(tries):
        try:
            r = requests.get(url, stream=True, timeout=20)
            ok = r.status_code == 200
            r.close()
            if ok:
                return True
        except requests.RequestException:
            pass
        time.sleep(5)
    return False


def wait_container(url, params, field, ok_values, bad_values, tries=24):
    for _ in range(tries):
        j = api("GET", url, params=params)
        status = j.get(field)
        if status in ok_values:
            return
        if status in bad_values:
            raise RuntimeError(f"Wadah media gagal diproses, status: {status}")
        time.sleep(5)
    raise RuntimeError("Wadah media belum siap setelah menunggu 2 menit.")


# ------------------------------------------------------------------ Instagram

def post_instagram(content, urls):
    base = f"https://graph.facebook.com/{GRAPH}"
    children = []
    for u in urls:
        j = api("POST", f"{base}/{IG_ID}/media",
                data={"image_url": u, "is_carousel_item": "true", "access_token": IG_TOKEN})
        children.append(j["id"])
    j = api("POST", f"{base}/{IG_ID}/media",
            data={"media_type": "CAROUSEL", "children": ",".join(children),
                  "caption": content["caption_ig"], "access_token": IG_TOKEN})
    cid = j["id"]
    wait_container(f"{base}/{cid}", {"fields": "status_code", "access_token": IG_TOKEN},
                   "status_code", {"FINISHED"}, {"ERROR", "EXPIRED"})
    j = api("POST", f"{base}/{IG_ID}/media_publish",
            data={"creation_id": cid, "access_token": IG_TOKEN})
    return j["id"]


# ------------------------------------------------------------------ Threads

def refresh_threads_token():
    """Perpanjang masa berlaku token Threads. Gagal di hari-hari awal itu normal (token harus berumur 24 jam)."""
    global TH_TOKEN
    try:
        j = api("GET", "https://graph.threads.net/refresh_access_token",
                params={"grant_type": "th_refresh_token", "access_token": TH_TOKEN})
        days = int(j.get("expires_in", 0)) // 86400
        print(f"Token Threads diperpanjang, berlaku sekitar {days} hari.")
        new = j.get("access_token")
        if new and new != TH_TOKEN:
            print("Catatan: Meta mengeluarkan token baru. Token lama tetap dipakai untuk hari ini.")
    except Exception as e:  # noqa: BLE001
        print("Info: token Threads belum bisa diperpanjang sekarang:", scrub(e))


def post_threads(content, urls):
    base = "https://graph.threads.net/v1.0"
    items = urls[:10]
    children = []
    for u in items:
        j = api("POST", f"{base}/{TH_ID}/threads",
                data={"media_type": "IMAGE", "image_url": u, "is_carousel_item": "true",
                      "access_token": TH_TOKEN})
        children.append(j["id"])
    # Tunggu setiap gambar selesai diproses sebelum digabung menjadi carousel.
    for child in children:
        wait_container(f"{base}/{child}", {"fields": "status", "access_token": TH_TOKEN},
                       "status", {"FINISHED"}, {"ERROR", "EXPIRED"})
    j = api("POST", f"{base}/{TH_ID}/threads",
            data={"media_type": "CAROUSEL", "children": ",".join(children),
                  "text": content["teks_threads"], "topic_tag": content.get("topic_tag") or "Skripsi",
                  "access_token": TH_TOKEN})
    cid = j["id"]
    time.sleep(20)
    wait_container(f"{base}/{cid}", {"fields": "status", "access_token": TH_TOKEN},
                   "status", {"FINISHED"}, {"ERROR", "EXPIRED"})
    j = api("POST", f"{base}/{TH_ID}/threads_publish",
            data={"creation_id": cid, "access_token": TH_TOKEN})
    return j["id"]


# ------------------------------------------------------------------ utama

def main():
    if not CONTENT.exists():
        sys.exit("out/content.json tidak ditemukan. Jalankan generate.py dulu.")
    content = json.loads(CONTENT.read_text(encoding="utf-8"))
    urls = [raw_url(p) for p in content["gambar"]]

    history = load_history()
    entry = next((h for h in history if h.get("tanggal") == TODAY), None)
    if entry is None:
        entry = {"tanggal": TODAY, "topik": content["topik"]}
        history.append(entry)
    force = os.environ.get("FORCE") == "1"

    print("Menunggu gambar tersedia di GitHub...")
    if not wait_url(urls[0]):
        sys.exit("Gambar belum bisa diakses publik. Pastikan repositori berstatus Public.")

    failures = []

    # Instagram hanya di hari tertentu; Threads tetap setiap hari.
    ig_days = {int(d) for d in (os.environ.get("IG_DAYS") or "1,3,4,5").split(",")}
    if datetime.date.today().weekday() not in ig_days:
        print("Instagram: bukan jadwal hari ini, dilewati.")
    elif IG_TOKEN and IG_ID:
        if entry.get("ig_id") and not force:
            print("Instagram: sudah diposting hari ini, dilewati.")
        else:
            try:
                entry["ig_id"] = post_instagram(content, urls)
                print("Instagram: berhasil diposting.")
            except Exception as e:  # noqa: BLE001
                failures.append("Instagram")
                print("Instagram GAGAL:", scrub(e))

    if TH_TOKEN and TH_ID:
        refresh_threads_token()
        if entry.get("threads_id") and not force:
            print("Threads: sudah diposting hari ini, dilewati.")
        else:
            try:
                entry["threads_id"] = post_threads(content, urls)
                print("Threads: berhasil diposting.")
            except Exception as e:  # noqa: BLE001
                failures.append("Threads")
                print("Threads GAGAL:", scrub(e))

    HISTORY.parent.mkdir(exist_ok=True)
    HISTORY.write_text(json.dumps(history[-120:], ensure_ascii=False, indent=2), encoding="utf-8")

    if failures:
        sys.exit("Gagal memposting ke: " + ", ".join(failures))


if __name__ == "__main__":
    main()
