"""Veritabanı, metin, görsel ve Reels video üretimini doğrulayan hızlı test."""
from __future__ import annotations

import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

from database import Database
from services.content_generator import generate_social_pack
from services.media_generator import generate_branded_image, generate_reels_from_photos


def main() -> None:
    tmp_dir = Path(tempfile.mkdtemp(prefix="emlak_test_"))
    test_db = Database(db_path=tmp_dir / "test.db")

    prop = test_db.add_property(
        {
            "listing_type": "satilik",
            "property_type": "Daire",
            "city": "İstanbul",
            "district": "Kadıköy",
            "neighborhood": "Suadiye",
            "title": "Deniz Manzaralı Geniş Balkonlu Lüks 3+1",
            "rooms": "3+1",
            "area_sqm": 145,
            "floor": "6. Kat",
            "price": 12500000,
            "features": "Deniz Manzaralı, Kapalı Otopark, Ebeveyn Banyolu",
            "owner_notes": "Gizli test notu",
        }
    )
    print("DB OK:", prop["code"])

    test_db.add_client_request(
        {
            "client_name": "Ahmet Yılmaz",
            "phone": "0532 000 00 00",
            "listing_type": "satilik",
            "district": "Kadıköy",
            "rooms": "3+1",
            "max_price": 15000000,
            "source": "office",
        }
    )
    matches = test_db.find_matching_requests(prop)
    assert len(matches) == 1, "Eşleşme bulunamadı!"
    print("MATCH OK:", matches[0]["client_name"])

    pack = generate_social_pack(prop)
    assert "instagram" in pack and "whatsapp" in pack and "portal" in pack
    assert "Gizli test notu" not in pack["whatsapp"]
    print("SOCIAL TEXT OK")

    sample_photos = []
    for i, color in enumerate([(52, 73, 94), (44, 62, 80)]):
        p = tmp_dir / f"sample_{i}.jpg"
        img = Image.new("RGB", (1600, 1200), color)
        ImageDraw.Draw(img).rectangle([200, 200, 1400, 1000], outline=(212, 175, 55), width=8)
        img.save(p, "JPEG")
        sample_photos.append(p)

    story = generate_branded_image(prop, sample_photos[0], "story")
    post = generate_branded_image(prop, sample_photos[0], "post")
    assert story.exists() and post.exists()
    print("IMAGES OK:", story.name, post.name)

    reels = generate_reels_from_photos(prop, sample_photos, seconds_per_photo=1.5)
    assert reels.exists() and reels.stat().st_size > 10_000
    print("REELS VIDEO OK:", reels.name, f"({reels.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
