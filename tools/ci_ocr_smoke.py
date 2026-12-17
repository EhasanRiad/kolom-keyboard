"""CI smoke (Windows): BUNDLED Tesseract must read a phone number.

v2.1.4 relied on Windows.Media.Ocr, which read nothing on the
runner (and on the user's PC) — warning-only smoke let that
ship.  Now the build stages Tesseract into tesseract-bundle/
(KOLOM_TESSERACT_DIR) and this smoke FAILS the build unless the
bundled engine extracts the exact number from a generated
image, including a white-on-dark variant like real order
screenshots.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import phone_ocr

PHONE = "01823881186"
ORDER_ID = "BS12263794751517"


def make_image(path, dark):
    from PIL import Image, ImageDraw, ImageFont
    bg, fg = ("#0a1620", "white") if dark else ("white", "black")
    img = Image.new("RGB", (1400, 430), bg)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 64)
    except Exception:
        font = ImageFont.load_default()
    draw.text((60, 60), "Thanks for your order", fill=fg, font=font)
    draw.text((60, 180), f"Phone: {PHONE}", fill=fg, font=font)
    draw.text((60, 290), f"Order Number: {ORDER_ID}", fill=fg, font=font)
    img.save(path)


def main():
    found = phone_ocr.find_tesseract()
    print("bundled tesseract:", found)
    if not found:
        print("FAIL: bundled Tesseract not found "
              "(KOLOM_TESSERACT_DIR / tesseract-bundle)")
        return 1
    ok = True
    for dark in (False, True):
        path = os.path.join(tempfile.mkdtemp(),
                            f"phone-{'dark' if dark else 'light'}.png")
        make_image(path, dark)
        text = phone_ocr.ocr_with_tesseract(path)
        phone = phone_ocr.extract_phone(text)
        order_id = phone_ocr.extract_order_id(text)
        print(f"dark={dark} OCR text:", repr(text))
        print(f"dark={dark} extracted:", phone, order_id)
        if order_id != ORDER_ID:
            print(f"FAIL: bundled Tesseract did not read order ID "
                  f"{ORDER_ID} from {'dark' if dark else 'light'} image")
            ok = False
        if phone != PHONE:
            print(f"FAIL: bundled Tesseract did not read {PHONE} "
                  f"from {'dark' if dark else 'light'} image")
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
