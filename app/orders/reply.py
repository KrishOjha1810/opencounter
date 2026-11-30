"""A bot reply: Roman text for the screen, Devanagari for the voice."""
from dataclasses import dataclass, field


@dataclass
class Reply:
    text: str
    hi: str = ""
    buttons: list = field(default_factory=list)   # [{"id", "label"}]
    order_id: int | None = None
    purchase_id: int | None = None
    line: str = "order"            # which chat it goes to
    to: str | None = None          # sender id on that line (party or phone)
    alert: bool = False
    image: str | None = None       # file in uploads shown in the chat (bill copy)
    document: str | None = None    # file in uploads sent as a document (bill PDF)
    unsure: bool = False           # the rules did not really understand this one
