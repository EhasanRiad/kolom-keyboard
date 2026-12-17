"""CI smoke (Windows): Windows.Media.Ocr path must not crash.

Generates an image with a phone number, OCRs it through
phone_ocr.ocr_image_file and prints what came back.  OCR
accuracy/language packs vary on runners, so a missing number
only warns; an exception fails.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import phone_ocr


def main():
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (900, 220), "white")
    draw = ImageDraw.Draw(img)
    draw.text((30, 80), "Phone: 01823881186", fill="black")
    path = os.path.join(tempfile.mkdtemp(), "phone.png")
    img = img.resize((1800, 440))
    img.save(path)
    text = phone_ocr.ocr_image_file(path)
    print("OCR text:", repr(text))
    phone = phone_ocr.extract_phone(text)
    print("extracted:", phone)
    if phone != "01823881186":
        print("WARNING: OCR did not read the number on this runner "
              "(language pack / accuracy) — path did not crash")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
