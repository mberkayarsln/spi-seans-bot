import re
import sys
import time
import requests
import os
from datetime import datetime
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

# ============================================================
# AYARLAR - burayi doldur
# ============================================================

TC = os.getenv("TC")
SIFRE = os.getenv("SIFRE")

# Telegram (BotFather'dan token, getUpdates'ten chat_id)
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

if not all([TC, SIFRE, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID]):
    print("HATA: TC, SIFRE, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID "
          ".env dosyasinda tanimli olmali.")
    sys.exit(1)

# Brans ve tesis GUID'leri (HTML'deki <option value=...> degerleri)
BRANS_ID = "59b7bd71-1aab-4751-8248-7af4a7790f8c"   # TENIS
TESIS_ID = "4efa01a8-dea2-4545-9996-9515a66538d2"   # TUZLA KAFKALE SPOR KOMPLEKSI

# Hangi seanslari istiyorsun? Filtreler (hepsi opsiyonel).
# - gunler: haftanin gunleri (bos liste = hepsi). Ornek: ["Cumartesi", "Pazar"]
# - saatler: seans baslangic saatleri (bos liste = hepsi). Ornek: ["20:00", "21:00"]
# Bos birakirsan o tesis/branstaki HER acik seans icin haber verir.
ISTENEN_GUNLER = []                 # ornek: ["Cumartesi", "Pazar"]
ISTENEN_SAATLER = []               # ornek: ["20:00"]  -> bos [] = tum saatler

# Kac saniyede bir kontrol (60-120 sn makul; cok sik atma)
KONTROL_ARALIGI_SN = 120

# ============================================================
# Sabitler
# ============================================================
BASE = "https://online.spor.istanbul"
LOGIN_URL = f"{BASE}/uyegiris"
UYESPOR_URL = f"{BASE}/uyespor"          # Seanslarim
SEANS_URL = f"{BASE}/uyeseanssecim"       # Seans secim
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/149.0.0.0 Safari/537.36")

FORM_HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded",
    "Origin": BASE,
}

# "Seans Sec (Rezervasyon Yap)" butonunun event target'i
SEANS_SEC_TARGET = "ctl00$pageContent$rptListe$ctl00$lbtnSeansSecim"
# Tesis dropdown'unun postback target'i
TESIS_TARGET = "ctl00$pageContent$ddlTesisFiltre"

# "Acik" seansin border rengi (sayfa lejantindan)
ACIK_RENK = "#08f51a"

# Ayni seansi tekrar bildirmemek icin hafiza
bildirilenler = set()


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def telegram_gonder(mesaj):
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            data={"chat_id": TELEGRAM_CHAT_ID, "text": mesaj,
                  "disable_web_page_preview": True},
            timeout=15,
        )
        if r.status_code != 200:
            log(f"!! Telegram hata: {r.status_code} {r.text[:200]}")
    except Exception as e:
        log(f"!! Telegram gonderilemedi: {e}")


def hidden_val(soup, name):
    el = soup.find("input", {"name": name})
    return el["value"] if el and el.has_attr("value") else ""


def all_hidden(soup):
    """Formdaki tum hidden inputlari dict olarak dondur (VIEWSTATE dahil)."""
    d = {}
    for el in soup.select("input[type=hidden]"):
        if el.get("name"):
            d[el["name"]] = el.get("value", "")
    return d


def login():
    """Login olur, oturumlu bir requests.Session dondurur."""
    s = requests.Session()
    s.headers.update({"User-Agent": UA})

    r = s.get(LOGIN_URL, timeout=20)
    soup = BeautifulSoup(r.text, "html.parser")

    payload = {
        "__EVENTTARGET": "",
        "__EVENTARGUMENT": "",
        "__VIEWSTATE": hidden_val(soup, "__VIEWSTATE"),
        "__VIEWSTATEGENERATOR": hidden_val(soup, "__VIEWSTATEGENERATOR"),
        "__EVENTVALIDATION": hidden_val(soup, "__EVENTVALIDATION"),
        "txtTCPasaport": TC,
        "txtSifre": SIFRE,
        "btnGirisYap": "Giriş Yap",
    }
    r = s.post(LOGIN_URL, data=payload, timeout=20,
               headers={**FORM_HEADERS, "Referer": LOGIN_URL})

    # Basari kontrolu: login sayfasinda kalmadiysak giris gecti
    if "uyegiris" in r.url.lower() and "cikis" not in r.text.lower():
        raise RuntimeError("Login basarisiz gorunuyor (TC/sifre veya sayfa degismis olabilir).")
    return s


def seanslari_cek(s):
    """
    Dogru akisi izleyerek seans HTML'ini dondurur:
    uyespor GET -> 'Seans Sec' postback -> brans+tesis postback.
    Session dustuyse RuntimeError('session_dustu') firlatir.
    """
    # 1) Seanslarim (uyespor) sayfasini GET
    r = s.get(UYESPOR_URL, timeout=20)
    if "txtSifre" in r.text and "uyegiris" in r.url.lower():
        raise RuntimeError("session_dustu")
    soup = BeautifulSoup(r.text, "html.parser")

    # "Seans Sec" butonu var mi? (paket satiri)
    btn = soup.find("a", id=lambda x: x and "lbtnSeansSecim" in x)
    if not btn:
        raise RuntimeError("Seans Sec butonu bulunamadi (paket/oturum sorunu olabilir).")
    href = btn.get("href", "")
    m = re.search(r"__doPostBack\('([^']+)'", href)
    seans_sec_target = m.group(1) if m else SEANS_SEC_TARGET

    # 2) 'Seans Sec' postback -> seans secim sayfasina gec
    payload = all_hidden(soup)
    payload.update({"__EVENTTARGET": seans_sec_target, "__EVENTARGUMENT": ""})
    r2 = s.post(UYESPOR_URL, data=payload, timeout=20,
                headers={**FORM_HEADERS, "Referer": UYESPOR_URL})
    soup2 = BeautifulSoup(r2.text, "html.parser")

    # 3) brans+tesis postback (bu sayfanin taze VIEWSTATE'i ile)
    payload3 = all_hidden(soup2)
    payload3.update({
        "__EVENTTARGET": TESIS_TARGET,
        "__EVENTARGUMENT": "",
        "ctl00$pageContent$ddlBransFiltre": BRANS_ID,
        "ctl00$pageContent$ddlTesisFiltre": TESIS_ID,
    })
    r3 = s.post(SEANS_URL, data=payload3, timeout=20,
                headers={**FORM_HEADERS, "Referer": SEANS_URL})
    return r3.text


def seanslari_parse(html_text):
    """
    Seans HTML'ini gezer, her seansi dict olarak dondurur:
    {gun, tarih, saat, salon, kontenjan, acik(bool)}
    """
    soup = BeautifulSoup(html_text, "html.parser")
    sonuc = []

    # Her gun bir col-md-1 panel; icinde panel-title (gun+tarih) ve seans "well"lari
    for col in soup.select("#dvScheduler .col-md-1"):
        title = col.select_one(".panel-title")
        if not title:
            continue
        # "Carsamba 08.07.2026" -> gun + tarih
        parcalar = list(title.stripped_strings)
        gun = parcalar[0] if parcalar else ""
        tarih = parcalar[1] if len(parcalar) > 1 else ""

        for well in col.select(".well"):
            style = well.get("style", "")
            m = re.search(r"border-color:\s*(#[0-9a-fA-F]{6})", style)
            renk = (m.group(1).lower() if m else "")

            saat_el = well.find("span", id=re.compile("lblSeansSaat"))
            saat = saat_el.get_text(strip=True) if saat_el else ""

            salon_el = well.find("label", title="Salon Adı")
            salon = salon_el.get_text(strip=True) if salon_el else ""

            kont_el = well.find("span", title="Kalan Kontenjan")
            kontenjan = kont_el.get_text(strip=True) if kont_el else "?"

            sonuc.append({
                "gun": gun, "tarih": tarih, "saat": saat,
                "salon": salon, "kontenjan": kontenjan,
                "acik": renk == ACIK_RENK,
            })
    return sonuc


def istenen_mi(seans):
    if ISTENEN_GUNLER and seans["gun"] not in ISTENEN_GUNLER:
        return False
    if ISTENEN_SAATLER:
        bas = seans["saat"].split("-")[0].strip()  # "20:00 - 21:00" -> "20:00"
        if bas not in ISTENEN_SAATLER:
            return False
    return True


def tek_tur(s):
    """Bir kontrol turu."""
    html_text = seanslari_cek(s)

    seanslar = seanslari_parse(html_text)
    if not seanslar:
        log("Uyari: 0 seans parse edildi. Sayfa yapisi degismis olabilir "
            "ya da o hafta hic seans yok.")
        return

    ilgili = [x for x in seanslar if istenen_mi(x)]
    acik = [x for x in ilgili if x["acik"]]
    log(f"{len(seanslar)} seans bulundu, {len(ilgili)} tanesi filtrene uyuyor, "
        f"{len(acik)} tanesi ACIK.")

    for x in acik:
        key = f"{x['tarih']}|{x['saat']}|{x['salon']}"
        if key in bildirilenler:
            continue
        bildirilenler.add(key)
        mesaj = (
            "🎾 ACIK SEANS BULUNDU!\n\n"
            f"Gun    : {x['gun']} {x['tarih']}\n"
            f"Saat   : {x['saat']}\n"
            f"Salon  : {x['salon']}\n"
            f"Kalan  : {x['kontenjan']}\n\n"
            "Hemen gir ve rezerve et:\n"
            f"{UYESPOR_URL}"
        )
        log(f">>> BILDIRIM: {key}")
        telegram_gonder(mesaj)


def main():
    log("Baslatiliyor...")
    telegram_gonder("✅ Seans izleyici basladi. Acik seans bulunca haber verecegim.")

    s = None
    while True:
        try:
            if s is None:
                log("Login olunuyor...")
                s = login()
                log("Login OK.")
            tek_tur(s)
        except RuntimeError as e:
            if "session_dustu" in str(e):
                log("Session dustu, yeniden login gerekecek.")
            else:
                log(f"Hata: {e}")
            s = None  # bir sonraki turda yeniden login
        except Exception as e:
            log(f"Beklenmeyen hata: {e}")
            s = None
        time.sleep(KONTROL_ARALIGI_SN)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Durduruldu.")
        sys.exit(0)