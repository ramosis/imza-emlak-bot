from __future__ import annotations

from functools import lru_cache
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from services.normalizer import tr_norm

# Türkçe gerçek ilan metinlerindeki karakter, boşluk ve hızlı yazım hatalarını yakalayan kurallar.
# Negatif koruma (örn. "asansörsüz", "takas olmaz", "iskansız") her zaman pozitif eşleşmeden önce kontrol edilir.

_HOOK_RULES: List[Dict[str, Any]] = [
    # --- 1. ACİLİYET, FIRSAT, TAKAS, PAZARLIK ---
    {
        "key": "urgent",
        "category": "urgency",
        "label": "🔥 Acil / İhtiyaçtan",
        "phrases": (
            "acil",
            "acıl",
            "aicl",
            "aclen",
            "aciln",
            "acilyet",
            "aciliyet",
            "acilen",
            "ivedilik",
            "zaruri",
            "ihtiyactan",
            "ihtiyacdan",
            "ihtyactan",
            "ihtyiacdan",
            "borctan",
            "borcdan",
            "borc nedeniyle",
            "nakit ihtiyac",
            "nakit sikis",
            "kelepir",
            "kelepr",
            "kelpir",
            "firsat",
            "frsat",
            "firsad",
            "emsalsiz",
            "sudan ucuz",
            "kelepir fiyat",
            "fiyat dustu",
            "fiyati dustu",
            "fiati dustu",
            "fiyat dusurduk",
            "fiyatini dusurdum",
            "son fiyat",
            "kacmaz",
            "kacirilmaz",
            "tayin nedeniyle",
            "tayinden dolayi",
            "sehir degisikligi",
        ),
        "spaceless": (
            "fiyatdustu",
            "fiyatidustu",
            "fiatidustu",
            "nakitihtiyac",
            "sudanucuz",
            "kelepirfiyat",
        ),
        "fuzzy": ("ihtiyactan", "kelepir", "emsalsiz", "acilyet", "zaruri"),
        "negatives": ("aciliyeti yok", "acil degil"),
    },
    {
        "key": "swap",
        "category": "urgency",
        "label": "🔄 Takas Olur",
        "phrases": (
            "takas",
            "taks",
            "takasli",
            "takasa",
            "trampa",
            "becayis",
            "arac takas",
            "araba takas",
            "oto takas",
            "daire takas",
            "arsa takas",
            "tarla takas",
            "mantikli takas",
        ),
        "spaceless": ("takasauygun", "takasolur", "aractakasi", "arabatakasi", "mantiklitakas"),
        "fuzzy": ("takasli", "trampa"),
        "negatives": (
            "takas yok",
            "takas olmaz",
            "takasa kapali",
            "takas dusunmuyoruz",
            "takas dusunulmez",
            "takas edilmez",
            "takas yapilmaz",
            "takassiz",
        ),
    },
    {
        "key": "negotiable",
        "category": "urgency",
        "label": "🤝 Pazarlıklı",
        "phrases": (
            "pazarlik",
            "pazrlik",
            "pazalik",
            "pazarlikli",
            "pazarliga acik",
            "cuzi pazarlik",
            "sunnettir",
            "arac basi pazarlik",
            "teklife acik",
        ),
        "spaceless": ("pazarlikpayi", "pazarligaacik", "cuzipazarlik"),
        "fuzzy": ("pazarlik", "pazarlikli"),
        "negatives": ("pazarliksiz", "pazarlik yok", "pazarlik olmaz", "tek fiyat", "net fiyat"),
    },
    {
        "key": "turnkey",
        "category": "positive",
        "label": "🔑 Boş / Hemen Teslim",
        "phrases": (
            "hemen teslim",
            "oturuma hazir",
            "oturmaya hazir",
            "anahtar teslim",
            "dairemiz bos",
            "evimiz bos",
            "bos daire",
            "bos teslim",
            "tasinmaya hazir",
        ),
        "spaceless": ("hementeslim", "oturumahazir", "anahtarteslim", "tasinmayahazir"),
        "fuzzy": (),
        "negatives": ("kiracili", "kiraci var"),
    },
    # --- 2. SİTE, SOSYAL İMKAN & KONFOR PRİMİ ---
    {
        "key": "in_site",
        "category": "social",
        "label": "🏢 Site İçi",
        "phrases": (
            "site ici",
            "site icerisi",
            "site icerisinde",
            "site icinde",
            "siteli",
            "butik site",
            "kapali site",
            "site gorevlisi",
            "kapici",
        ),
        "spaceless": ("siteici", "siteicerisinde", "siteicinde", "sitegorevlisi"),
        "fuzzy": (),
        "negatives": ("site icerisinde hayir", "site ici degil", "site icinde degil", "site disi", "mustakil girisli"),
    },
    {
        "key": "security",
        "category": "social",
        "label": "🛡 7/24 Güvenlik",
        "phrases": (
            "7/24 guvenlik",
            "guvenlikli",
            "ozel guvenlik",
            "guvenlik kamera",
            "kamerali sistem",
            "sifreli giris",
            "bekcili",
        ),
        "spaceless": ("ozelguvenlik", "guvenlikli", "sifreligiris"),
        "fuzzy": ("guvenlikli",),
        "negatives": ("guvenlik yok",),
    },
    {
        "key": "parking",
        "category": "social",
        "label": "🚗 Otopark / Garaj",
        "phrases": (
            "kapali otopark",
            "acik otopark",
            "yeralti otopark",
            "otopark",
            "otapark",
            "otoprk",
            "garaj",
            "garajli",
            "araclik",
        ),
        "spaceless": ("kapaliotopark", "acikotopark", "kapaligaraj", "ozelotopark"),
        "fuzzy": ("otopark", "otoparkli"),
        "negatives": ("otopark yok", "otoparksiz", "garaj yok"),
    },
    {
        "key": "pool_sport",
        "category": "social",
        "label": "🏊 Havuz / Sosyal Tesis",
        "phrases": (
            "yuzme havuzu",
            "kapali havuz",
            "havuzlu",
            "havuz",
            "havz",
            "sosyal tesis",
            "spor salonu",
            "fitness",
            "fitnes",
            "sauna",
            "hamam",
            "turk hamami",
            "cocuk oyun",
            "cocuk parki",
            "kamelya",
            "basketbol sahasi",
            "yuruyus yolu",
        ),
        "spaceless": ("yuzmehavuzu", "sosyaltesis", "sporsalonu", "cocukoyun", "yuruyusyolu"),
        "fuzzy": ("fitness", "sosyal"),
        "negatives": ("havuz yok",),
    },
    {
        "key": "floor_heating",
        "category": "social",
        "label": "♨️ Yerden Isıtma",
        "phrases": (
            "yerden isitma",
            "yerdn isitma",
            "alttan isitma",
            "yerden istma",
            "alttan istma",
            "bireysel yerden",
        ),
        "spaceless": ("yerdenisitma", "alttanisitma", "yerdnisitma"),
        "fuzzy": (),
        "negatives": (),
    },
    {
        "key": "smart_home",
        "category": "social",
        "label": "📱 Akıllı Ev / Lüks",
        "phrases": (
            "akilli ev",
            "akilli daire",
            "jakuzi",
            "somine",
            "kis bahcesi",
            "ultra luks",
            "ankastre set",
            "akilli sistem",
        ),
        "spaceless": ("akilliev", "akillidaire", "kisbahcesi", "ultraluks"),
        "fuzzy": ("jakuzi",),
        "negatives": (),
    },
    {
        "key": "parent_bath",
        "category": "social",
        "label": "🚿 Ebeveyn Banyo / Giyinme",
        "phrases": (
            "ebeveyn banyo",
            "ebebeyn banyo",
            "ebeven banyo",
            "ebeveyin banyo",
            "giyinme odasi",
            "giyinme dolabi",
            "cift banyo",
            "cift wc",
        ),
        "spaceless": ("ebeveynbanyo", "ebebeynbanyo", "giyinmeodasi", "ciftbanyo"),
        "fuzzy": ("ebeveyn", "giyinme"),
        "negatives": ("ebeveyn banyo yok",),
    },
    {
        "key": "elevator",
        "category": "positive",
        "label": "🛗 Asansörlü",
        "phrases": (
            "asansorlu",
            "asansor",
            "asonsor",
            "asansr",
            "cift asansor",
            "yuk asansoru",
        ),
        "spaceless": ("ciftasansor",),
        "fuzzy": ("asansor", "asansorlu"),
        "negatives": ("asansorsuz", "asansor yok", "asansoru yok", "asansor bulunmuyor", "asansor yoktur"),
    },
    {
        "key": "no_elevator",
        "category": "risk",
        "label": "⚠️ Asansörsüz",
        "phrases": ("asansorsuz", "asansor yok", "asansoru yok", "asansor bulunmuyor", "asansor yoktur"),
        "spaceless": ("asansorsuz", "asansoryok"),
        "fuzzy": ("asansorsuz",),
        "negatives": (),
    },
    {
        "key": "balcony_terrace",
        "category": "positive",
        "label": "🌤 Geniş Balkon / Teras",
        "phrases": (
            "cam balkon",
            "cambalkon",
            "cift balkon",
            "genis balkon",
            "terasli",
            "teras",
            "kiler",
            "camasir odasi",
            "mantolama",
            "jenerator",
            "jenarator",
        ),
        "spaceless": ("cambalkon", "ciftbalkon", "genisbalkon", "camasirodasi"),
        "fuzzy": ("mantolama", "jenerator"),
        "negatives": ("balkon yok", "balkonsuz"),
    },
    # --- 3. DURUM, HUKUKİ & DEĞER SİNYALLERİ ---
    {
        "key": "no_expense",
        "category": "positive",
        "label": "✨ Masrafsız / Yapılı",
        "phrases": (
            "masrafsiz",
            "masrafsz",
            "masrafi yok",
            "sifir ayarinda",
            "sifir gibi",
            "komple tadilatli",
            "yeni tadilatli",
            "a dan z ye yenilenmis",
            "full yapili",
            "ful yapili",
            "lux yapili",
            "luks yapili",
            "ici yapili",
        ),
        "spaceless": ("masrafsiz", "sifirayarinda", "fullyapili", "fulyapili", "kompletadilat"),
        "fuzzy": ("masrafsiz",),
        "negatives": ("masrafli", "tadilat ister", "tadilat gerek", "tadilat lazim", "tadilatlik"),
    },
    {
        "key": "needs_renovation",
        "category": "risk",
        "label": "⚠️ Masraflı / Tadilat İster",
        "phrases": (
            "masrafli",
            "tadilat ister",
            "tadilata uygun",
            "tadilat gerek",
            "tadilatlik",
            "bakimsiz",
            "eski yapi",
            "orijinal hali",
        ),
        "spaceless": ("tadilatister", "tadilatgerek", "tadilatauygun", "tadilatlik"),
        "fuzzy": ("masrafli", "tadilatlik", "bakimsiz"),
        "negatives": ("masrafsiz", "masrafi yok", "tadilatli"),
    },
    {
        "key": "furnished",
        "category": "positive",
        "label": "🛋 Eşyalı / Mobilyalı",
        "phrases": ("esyali", "full esyali", "ful esyali", "mobilyali", "beyaz esyali"),
        "spaceless": ("fullesyali", "fulesyali", "beyazesyali"),
        "fuzzy": ("mobilyali",),
        "negatives": ("esyasiz", "mobilyasiz", "esyali degil", "esyalar haric"),
    },
    {
        "key": "ground_basement",
        "category": "risk",
        "label": "📉 Bodrum / Kot / Zemin",
        "phrases": (
            "bodrum kat",
            "kot 1",
            "kot 2",
            "kot 3",
            "kot-1",
            "kot-2",
            "ters dubleks",
            "bahce kati",
            "yuksek giris",
            "zemin kat",
            "duz giris daire",
            "cati kati",
            "son kat",
            "cati dubleks",
            "kuzey cephe",
            "karanlik oda",
        ),
        "spaceless": ("bodrumkat", "tersdubleks", "bahcekati", "yuksekgiris", "zeminkat", "catikati", "kuzeycephe"),
        "fuzzy": ("bodrum",),
        "negatives": (),
    },
    {
        "key": "mid_south_floor",
        "category": "positive",
        "label": "☀️ Ara Kat / Güney Cephe",
        "phrases": (
            "ara kat",
            "arakat",
            "guney cephe",
            "guney dogu",
            "guney bati",
            "onu acik",
            "kose daire",
            "panoramik",
            "vadi manzara",
            "sehir manzara",
        ),
        "spaceless": ("arakat", "guneycephe", "onuacik", "kosedaire"),
        "fuzzy": ("panoramik",),
        "negatives": (),
    },
    {
        "key": "credit_ok",
        "category": "positive",
        "label": "🏦 Krediye Uygun & İskanlı",
        "phrases": (
            "krediye uygun",
            "kredi cikar",
            "tamamina kredi",
            "iskanli",
            "iskani var",
            "iskani alinmis",
            "kat mulkiyet",
        ),
        "spaceless": ("krediyeuygun", "kredicikar", "katmulkiyet", "katmulkiyetli"),
        "fuzzy": ("iskanli", "mulkiyet"),
        "negatives": ("krediye uygun degil", "kredi cikmaz", "krediye kapali", "iskansiz", "iskan yok", "iskani yok"),
    },
    {
        "key": "no_credit",
        "category": "risk",
        "label": "⚠️ İskansız / Krediye Uygun Değil",
        "phrases": (
            "krediye uygun degil",
            "kredi cikmaz",
            "krediye kapali",
            "iskansiz",
            "iskan yok",
            "iskani yok",
            "iskan alinmamis",
            "hisseli tapu",
            "hisseli",
            "hiseli",
            "kat irtifaki",
            "kentsel donusum",
            "sobali",
        ),
        "spaceless": ("krediyeuygundegil", "kredicikmaz", "iskansiz", "iskanyok", "hisselitapu", "katirtifaki"),
        "fuzzy": ("iskansiz", "irtifaki"),
        "negatives": (),
    },
    {
        "key": "tenant",
        "category": "risk",
        "label": "🔑 Kiracılı",
        "phrases": ("kiracili", "icinde kiraci", "kiraci mevcut", "kiracisi var", "kiraci cikacak"),
        "spaceless": ("icindekiraci", "kiracimevcut"),
        "fuzzy": ("kiracili",),
        "negatives": ("kiraci yok", "kiracisiz", "kurumsal kiracili"),
    },
    # --- 4. TİCARİ & YATIRIM ---
    {
        "key": "high_yield",
        "category": "commercial",
        "label": "💼 Yatırımlık / Kurumsal Kiracılı",
        "phrases": (
            "kurumsal kiracili",
            "yuksek kira getirili",
            "kira getirili",
            "amortismani kisa",
            "yatirimlik",
            "yatirima uygun",
            "hazir musteri",
            "isleme ruhsatli",
            "oturma ruhsatli",
        ),
        "spaceless": ("kurumsalkiracili", "kiragetirili", "yatirimlik", "yatirimauygun"),
        "fuzzy": ("yatirimlik",),
        "negatives": (),
    },
    {
        "key": "commercial_specs",
        "category": "commercial",
        "label": "🏪 Cadde / Bacalı / Asma Kat",
        "phrases": (
            "islek cadde",
            "cadde uzeri",
            "cadde cephe",
            "kose basi",
            "kosebasi",
            "vitrinli",
            "bacali",
            "baca ruhsat",
            "asma kat",
            "trifaze",
            "sanayi elektrigi",
            "tir yanasir",
            "devren",
        ),
        "spaceless": ("caddeuzeri", "caddecephe", "kosebasi", "asmakat", "sanayielektrigi"),
        "fuzzy": ("trifaze", "vitrinli"),
        "negatives": (),
    },
    # --- 5. ARSA / TARLA / BAĞ & BAHÇE ---
    {
        "key": "land_zoned",
        "category": "land",
        "label": "📜 İmarlı / Müstakil Tapu",
        "phrases": (
            "mustakil tapu",
            "musatkil tapu",
            "tek tapu",
            "imarli",
            "konut imarli",
            "ticari imarli",
            "sanayi imarli",
            "villa imarli",
            "ifrazli",
            "parselli",
            "emsal",
            "kaks",
            "taks",
            "kat karsiligi",
        ),
        "spaceless": ("mustakiltapu", "tektapu", "konutimarli", "ticariimarli", "katkarsiligi"),
        "fuzzy": ("mustakil", "ifrazli", "parselli"),
        "negatives": ("imarsiz", "imar yok", "hisseli"),
    },
    {
        "key": "land_infra",
        "category": "land",
        "label": "🛣 Yola Cephe / Altyapılı",
        "phrases": (
            "yola cephe",
            "kadastro yolu",
            "asfalt yol",
            "asfalt cephe",
            "kose parsel",
            "sondaj",
            "artezyen",
            "damlama sulama",
            "elektrik su",
            "tel orgu",
            "hobi bahcesi",
            "meyve agacli",
            "konteyner",
            "prefabrik",
            "prafabrik",
        ),
        "spaceless": ("yolacephe", "kadastroryolu", "kadastroyolu", "asfaltecephe", "koseparsel", "hobibahcesi"),
        "fuzzy": ("kadastro", "artezyen", "prefabrik"),
        "negatives": ("yolu yok", "yolsuz"),
    },
    # --- 6. KÜTAHYA ÖZEL ÇEKİM NOKTALARI ---
    {
        "key": "kutahya_hospital",
        "category": "location",
        "label": "🏥 Hastane Yakını",
        "phrases": (
            "sehir hastanesi",
            "sehir hastane",
            "evliya celebi hastane",
            "devlet hastanesi",
            "hastane karsisi",
            "hastane yakini",
            "saglik bilimleri",
        ),
        "spaceless": ("sehirhastanesi", "hastanekarsisi", "hastaneyakini", "saglikbilimleri"),
        "fuzzy": (),
        "negatives": (),
    },
    {
        "key": "kutahya_uni",
        "category": "location",
        "label": "🎓 Üni / Kampüs Yakını",
        "phrases": (
            "dumlupinar uni",
            "dumlupinar universite",
            "dpu",
            "germiyan kampus",
            "germiyan kampusu",
            "evliya celebi kampus",
            "universite yakini",
            "ogrenciye uygun",
        ),
        "spaceless": ("dumlupinaruniversitesi", "germiyankampusu", "universiteyakini"),
        "fuzzy": ("universite", "germiyan"),
        "negatives": (),
    },
    {
        "key": "kutahya_center_hub",
        "category": "location",
        "label": "🛍 AVM / Adliye / Meydan",
        "phrases": (
            "sera avm",
            "sera kutahya",
            "zafer meydan",
            "sevgi yolu",
            "adliye sarayi",
            "adliye yakini",
            "adalet sarayi",
            "osb",
            "30 agustos osb",
            "organize sanayi",
            "otogar",
            "sporkent",
        ),
        "spaceless": ("seraavm", "serakutahya", "zafermeydani", "sevgiyolu", "adliyeyakini", "organizesanayi"),
        "fuzzy": ("sporkent",),
        "negatives": (),
    },
    {
        "key": "kutahya_thermal",
        "category": "location",
        "label": "♨️ Termal / Yoncalı",
        "phrases": ("yoncali", "kaplica", "termal", "ilica"),
        "spaceless": ("yoncali",),
        "fuzzy": ("yoncali", "kaplica"),
        "negatives": (),
    },
]

_BUILDER_SUFFIXES = (
    "İnşaat",
    "Insaat",
    "Yapı",
    "Yapi",
    "Grup",
    "Evleri",
    "Konutları",
    "Konutlari",
    "Sitesi",
    "Residence",
    "Rezidans",
    "Konakları",
    "Konaklari",
    "Towers",
    "Plaza",
    "Life",
    "Loft",
    "Park",
)

_BUILDER_STOPWORDS = {
    "yeni",
    "satilik",
    "kiralik",
    "devren",
    "sahibinden",
    "acil",
    "aicl",
    "acilen",
    "ihtiyactan",
    "ihtiyacdan",
    "borctan",
    "borcdan",
    "luks",
    "lux",
    "ferah",
    "temiz",
    "guzel",
    "merkez",
    "merkezde",
    "kutahya",
    "daire",
    "villa",
    "mustakil",
    "site",
    "bina",
    "icinde",
    "ici",
    "ic",
    "sifir",
    "genis",
    "masrafsiz",
    "kose",
    "cadde",
    "yakin",
    "yakini",
    "karsisi",
    "harika",
    "firsat",
    "kelepir",
    "emsalsiz",
    "yatirimlik",
    "ozel",
    "butik",
    "modern",
    "elit",
    "uygun",
}

_BUILDER_FUZZY_STOPS = tuple(w for w in _BUILDER_STOPWORDS if len(w) >= 6)


def _is_builder_noise(word: str) -> bool:
    wn = _collapse_repeats(tr_norm(word))
    if not wn or len(wn) < 3 or wn in _BUILDER_STOPWORDS:
        return True
    for sw in _BUILDER_FUZZY_STOPS:
        max_d = 2 if len(sw) >= 9 else 1
        if abs(len(wn) - len(sw)) <= max_d and wn[:1] == sw[:1] and _damerau_within(wn, sw, max_d):
            return True
    return False


_BUILDER_RE = re.compile(
    r"\b([A-Za-zÇĞİÖŞÜçğıöşü0-9]{2,}(?:\s+[A-Za-zÇĞİÖŞÜçğıöşü0-9]{2,}){0,2}\s+"
    r"(?:" + "|".join(_BUILDER_SUFFIXES) + r"))\b",
    re.IGNORECASE,
)


def _collapse_repeats(text: str) -> str:
    """Ardışık 2+ aynı harfi tek harfe indirgeyerek 'aaacilll' -> 'acil' eşleşmesini sağlar."""
    return re.sub(r"([a-z0-9])\1+", r"\1", text)


def _damerau_within(a: str, b: str, max_dist: int) -> bool:
    """Bitişik harf yer değiştirmesi (aicl <-> acil) dahil sınırlı düzenleme mesafesi."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > max_dist:
        return False
    # Tek-karakter komşu swap veya max_dist <= 2 Wagner-Fischer
    prev2 = None
    prev1 = list(range(lb + 1))
    for i in range(1, la + 1):
        curr = [i] + [0] * lb
        ai = a[i - 1]
        for j in range(1, lb + 1):
            cost = 0 if ai == b[j - 1] else 1
            best = min(prev1[j] + 1, curr[j - 1] + 1, prev1[j - 1] + cost)
            if i > 1 and j > 1 and ai == b[j - 2] and a[i - 2] == b[j - 1] and prev2 is not None:
                best = min(best, prev2[j - 2] + 1)
            curr[j] = best
        if min(curr) > max_dist:
            return False
        prev2, prev1 = prev1, curr
    return prev1[lb] <= max_dist


def extract_builder_name(raw_texts: Iterable[str]) -> str:
    """Başlık veya açıklamada geçen site/proje/müteahhit adını (gürültüyü eleyerek) ayıklar."""
    for txt in raw_texts:
        s = str(txt or "").strip()
        if not s:
            continue
        for m in _BUILDER_RE.finditer(s):
            cand = re.sub(r"\s+", " ", m.group(1)).strip()
            words = cand.split()
            while len(words) >= 2 and _is_builder_noise(words[0]):
                words.pop(0)
            if len(words) < 2:
                continue
            if all(_is_builder_noise(w) for w in words[:-1]):
                continue
            cleaned = " ".join(w.title() if w.isupper() else w for w in words)
            return cleaned[:60]
    return ""


def _rule_matches(
    rule: Dict[str, Any],
    folded: str,
    collapsed: str,
    spaceless: str,
    tokens: List[str],
    collapsed_tokens: List[str],
) -> bool:
    for neg in rule.get("negatives") or ():
        n_fold = tr_norm(neg)
        n_sp = re.sub(r"[^a-z0-9]", "", n_fold)
        if n_fold in folded or (n_sp and len(n_sp) >= 6 and n_sp in spaceless):
            return False

    for ph in rule.get("phrases") or ():
        p_fold = tr_norm(ph)
        p_coll = _collapse_repeats(p_fold)
        # Kısa kelimeler (<=5 karakter: "acil", "taks", "havuz", "dpu", "osb") kelime sınırıyla aransın
        if len(p_fold) <= 5 and " " not in p_fold:
            if re.search(rf"(?<![a-z0-9]){re.escape(p_fold)}(?:l[iu]|da|de|ta|te|tan|ten|dan|den|lik|dir|ci)?(?![a-z0-9])", folded):
                return True
            if re.search(rf"(?<![a-z0-9]){re.escape(p_coll)}(?:l[iu]|da|de|tan|ten|dir)?(?![a-z0-9])", collapsed):
                return True
        else:
            if p_fold in folded or p_coll in collapsed:
                return True

    for sph in rule.get("spaceless") or ():
        sp = re.sub(r"[^a-z0-9]", "", tr_norm(sph))
        if sp and sp in spaceless:
            return True

    fuzzy_stems = rule.get("fuzzy") or ()
    if fuzzy_stems:
        cand_pool = set(t for t in (*tokens, *collapsed_tokens) if len(t) >= 5)
        for stem in fuzzy_stems:
            st = tr_norm(stem)
            max_d = 2 if len(st) >= 9 else 1
            for tok in cand_pool:
                if abs(len(tok) - len(st)) > max_d:
                    continue
                if tok[:1] != st[:1] and tok[:2] != st[:2]:
                    # Baş harf kayması yoksa veya kısa swap değilse atla
                    if len(st) < 6:
                        continue
                if _damerau_within(tok, st, max_d):
                    return True
    return False


@lru_cache(maxsize=4096)
def _extract_hooks_cached(
    raw_blob: str,
    in_site_flag: int,
    explicit_builder: str,
    title_str: str,
    desc_str: str,
) -> Tuple[Tuple[Tuple[str, str, str], ...], frozenset[str], str, bool]:
    folded = tr_norm(raw_blob)
    collapsed = _collapse_repeats(folded)
    spaceless = re.sub(r"[^a-z0-9]", "", collapsed)
    tokens = re.findall(r"[a-z0-9]+", folded)
    collapsed_tokens = [_collapse_repeats(t) for t in tokens]

    hooks: List[Tuple[str, str, str]] = []
    keys: set[str] = set()
    if raw_blob:
        for rule in _HOOK_RULES:
            if _rule_matches(rule, folded, collapsed, spaceless, tokens, collapsed_tokens):
                k = rule["key"]
                keys.add(k)
                hooks.append((k, rule["label"], rule["category"]))

    if in_site_flag == 1 and "in_site" not in keys:
        keys.add("in_site")
        hooks.append(("in_site", "🏢 Site İçi", "social"))

    builder = explicit_builder or extract_builder_name([title_str, desc_str])
    is_in_site = bool(keys & {"in_site", "security", "pool_sport"})
    return (tuple(hooks), frozenset(keys), builder, is_in_site)


def extract_listing_hooks(item: Dict[str, Any], include_internal: bool = False) -> Dict[str, Any]:
    """
    Başlık, açıklama, özellikler ve teknik satırlardan hatalı yazım toleranslı
    emlak hook sinyallerini ve varsa müteahhit/site adını çıkarır (LRU önbellekli).
    """
    title_str = str(item.get("title") or "")
    desc_str = str(item.get("description") or "")
    explicit_builder = str(item.get("builder_name") or "").strip()
    text_fields = [
        title_str,
        str(item.get("specs_text") or ""),
        str(item.get("features") or ""),
        desc_str,
        str(item.get("building_age") or ""),
        str(item.get("heating") or ""),
        str(item.get("zoning_status") or ""),
        explicit_builder,
    ]
    if include_internal:
        text_fields.append(str(item.get("notes") or ""))
        text_fields.append(str(item.get("owner_notes") or ""))

    raw_blob = " | ".join(t for t in text_fields if t).strip()
    in_site_flag = 1 if int(item.get("in_site") or 0) == 1 else 0
    hooks_t, keys_f, builder, is_in_site = _extract_hooks_cached(
        raw_blob, in_site_flag, explicit_builder, title_str, desc_str
    )
    return {
        "hooks": [{"key": k, "label": lbl, "category": cat} for k, lbl, cat in hooks_t],
        "keys": set(keys_f),
        "builder_name": builder,
        "in_site": is_in_site,
    }
