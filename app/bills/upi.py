"""UPI payment QR for the bill (segno, BSD licence).

The QR holds a standard UPI deep link that any UPI app opens with the
payee, amount and note filled in:
  upi://pay?pa=<VPA>&pn=<name>&am=<amount>&tn=Bill <no>&cu=INR
The VPA comes from OC_UPI_VPA; the default is an obviously fake demo id
and is printed with "(demo)" next to it."""
from urllib.parse import quote

import segno
from PIL import Image

from .. import config
from ..seed import data


def is_demo() -> bool:
    return config.UPI_VPA == config.UPI_VPA_DEFAULT


def vpa_label() -> str:
    return config.UPI_VPA + (" (demo)" if is_demo() else "")


def uri(amount: float, bill_no) -> str:
    name = config.UPI_NAME or data.COMPANY["name"]
    return ("upi://pay?pa=" + quote(config.UPI_VPA, safe="@.-_") +
            "&pn=" + quote(name, safe="") +
            f"&am={amount:.2f}" +
            "&tn=" + quote(f"Bill {bill_no}", safe="") +
            "&cu=INR")


def qr(link: str):
    return segno.make(link, error="m", micro=False)


def image(link: str, scale: int = 6, border: int = 2) -> Image.Image:
    """The QR as a black on white PIL image, scale pixels per module."""
    m = qr(link).matrix
    n = len(m)
    size = (n + 2 * border) * scale
    img = Image.new("RGB", (size, size), (255, 255, 255))
    px = img.load()
    for r, row in enumerate(m):
        for c, dark in enumerate(row):
            if dark:
                x0, y0 = (c + border) * scale, (r + border) * scale
                for y in range(y0, y0 + scale):
                    for x in range(x0, x0 + scale):
                        px[x, y] = (0, 0, 0)
    return img
