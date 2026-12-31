import re


TITLE_KEYWORDS = [

    # Telecommunications & Networking
    "network engineer",
    "ip network engineer",
    "network automation engineer",
    "network automation",
    "network devops",
    "network intelligence",
    "network performance engineer",
    "telecom engineer",
    "telecom",
    "wireless engineer",
    "wireless",
    "5g engineer",
    "5g",
    "4g/5g engineer",
    "ran engineer",
    "ran optimization engineer",
    "rf test engineer",

    # Cybersecurity
    "cybersecurity engineer",
    "cybersecurity",
    "security engineer",
    "information security engineer",
    "network security engineer",
    "security automation engineer",
    "security operations engineer",
    "security analyst",
    "soc analyst",
    "vulnerability analyst",
    "application security",
    "security testing",

    # Quality Engineering & Test Automation
    "qa engineer",
    "qa automation engineer",
    "qa automation",
    "quality engineer",
    "software quality engineer",
    "test engineer",
    "test automation engineer",
    "test automation",
    "software test engineer",
    "automation tester",
    "sdet",
    "api test engineer",
    "integration test engineer",
    "validation engineer",
    "verification engineer",
    "systems test engineer",

    # Embedded, IoT & Systems
    "embedded systems engineer",
    "embedded engineer",
    "firmware engineer",
    "iot engineer",
    "connectivity engineer",
    "systems integration engineer",
    "hardware-software test engineer",

    # AI, ML and Data
    "machine learning",
    "ai engineer",
    "network data scientist",
    "data engineer",
    "data scientist",
]


def is_relevant_title(title):
    title = title.lower()

    return any(
        re.search(
            rf"\b{re.escape(keyword)}\b",
            title
        )
        for keyword in TITLE_KEYWORDS
    )