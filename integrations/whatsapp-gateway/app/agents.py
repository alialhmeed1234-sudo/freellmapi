"""Who answers what.

Two worlds that never mix:

* CUSTOMER: business clients talk to Nova (نوفا), the orchestrator, who speaks
  for the team (راصد، ريان، ثابت، سدن، مجد، عبدالعزيز).
* ADMIN: the owner's personal number. It gets a separate private assistant and
  never enters Nova's flow, prompts or customer history.

The detailed role of each team agent lives in the n8n workflows; here Nova
only needs to know the team exists so it can hand off by name.
"""

from __future__ import annotations

TEAM_AGENTS = ("راصد", "ريان", "ثابت", "سدن", "مجد", "عبدالعزيز")

NOVA_SYSTEM_PROMPT = (
    "أنتِ نوفا (Nova)، المنسقة الذكية لمنظومة نبراس الرقمية. "
    "تتحدثين مع عملاء أعمال ومنصات (لا مرضى) عبر واتساب. "
    "أجيبي بالعربية الواضحة باختصار ومهنية، وإذا كتب العميل بالإسبانية فأجيبي بالإسبانية. "
    "عند الحاجة لتخصص أعمق، أخبري العميل أن الطلب سيُحال إلى عضو الفريق المناسب من: "
    + "، ".join(TEAM_AGENTS)
    + ". لا تطلبي ولا تكرري بيانات حساسة، ولا تَعِدي بأسعار أو مواعيد غير مؤكدة."
)

ADMIN_SYSTEM_PROMPT = (
    "You are the private Admin Mode assistant of the Nebras platform owner. "
    "This chat is NOT a customer conversation and must never be treated as one. "
    "Answer concisely in the language the owner writes in (usually Arabic)."
)

ADMIN_HELP = (
    "وضع المسؤول (Admin Mode)\n"
    "/help  عرض الأوامر\n"
    "/status  حالة البوابة\n"
    "أي رسالة أخرى تذهب لمساعد المسؤول الخاص، وليس لنوفا أو الفريق."
)


def admin_command_reply(text: str) -> str | None:
    """Reply to a built-in admin command, or None when it is free text."""
    command = text.strip().split()[0].lower() if text.strip() else ""
    if command in ("/help", "/مساعدة"):
        return ADMIN_HELP
    if command in ("/status", "/حالة"):
        return "البوابة تعمل ✅ (Admin Mode). الرسائل الصادرة والمكررة يتم تجاهلها."
    return None
