"""Pre-load the demo user, fridge state, and matcha trigger.

Run once before a live demo:

    python seed_demo.py +15555550100 ./demo_fridge.jpg

It will:
  1. Upsert prefs + the cached DEMO_PANTRY items into HydraDB under that phone.
  2. Print the sha256 of the supplied fridge image so you can paste it into
     DEMO_FRIDGE_HASH in your .env (the vision module will short-circuit on
     that hash and return the cached pantry).

You can skip the image arg if you only need to seed HydraDB.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from app import memory
from app.demo_data import DEMO_PANTRY


def main() -> None:
    if len(sys.argv) < 2:
        print("usage: python seed_demo.py <phone> [fridge_image.jpg]")
        sys.exit(1)
    phone = sys.argv[1]

    memory.set_prefs(phone, allergies=[], skill_level="intermediate", dietary=[])
    memory.upsert_pantry_items(phone, DEMO_PANTRY)
    print(f"✅ Seeded {len(DEMO_PANTRY)} pantry items + prefs for {phone}")

    if len(sys.argv) >= 3:
        img_path = Path(sys.argv[2])
        digest = hashlib.sha256(img_path.read_bytes()).hexdigest()
        print(f"\n👇 Put this in your .env so DEMO_MODE recognizes the photo:")
        print(f"DEMO_FRIDGE_HASH={digest}")
        print(f"DEMO_MODE=true")
        print(
            "\nAlso set DEMO_VIDEO_URL to a pre-generated PixVerse URL for the "
            "showcase recipe so video playback is instant on stage."
        )


if __name__ == "__main__":
    main()
