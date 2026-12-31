"""
Skill gap classifier.

Sorts the skill gaps reported by Stage 2 into three tiers:
1. MISSING: usually needs substantial new experience.
2. PARTIAL: often close to skills an engineer already has.
3. STRATEGIC: useful additions for the target tracks.
"""

import re
from typing import Any, Dict, List, Optional, Tuple

# Default tiers per skill family. They estimate how much work a gap usually takes
# to close and do not describe a specific candidate.
TAXONOMY_RULES = [
    # 1. MISSING (usually needs substantial new experience)
    (
        r"\b(ebpf|xdp|kernel|bpf)\b",
        "eBPF / Kernel",
        "MISSING",
        "Kernel-level tracing. Usually needs hands-on systems work.",
    ),
    (
        r"\b(go|golang)\b",
        "Go (Golang)",
        "MISSING",
        "Compiled language common in infrastructure teams. Needs a working project.",
    ),
    (
        r"\b(rust)\b",
        "Rust",
        "MISSING",
        "Systems language with a steep learning curve. Needs a working project.",
    ),
    (
        r"\b(c\+\+|embedded c|c/c\+\+)\b",
        "C / C++ Systems",
        "MISSING",
        "Low-level systems programming. Usually needs professional experience.",
    ),
    (
        r"\b(kubernetes|k8s|helm|istio)\b",
        "Kubernetes",
        "MISSING",
        "Container orchestration. Needs experience with a running cluster.",
    ),
    (
        r"\b(reverse engineering|malware|ghidra|ida pro|yara|exploit|threat actor)\b",
        "Malware / Reverse Engineering",
        "MISSING",
        "Specialist security field. Needs dedicated training.",
    ),
    (
        r"\b(deepspeed|megatron|distributed training|pretraining|phd)\b",
        "Distributed ML Training",
        "MISSING",
        "Large-scale model training. Usually a research or senior ML requirement.",
    ),

    # 2. STRATEGIC (useful additions for the target tracks)
    (
        r"\b(zero trust|ztna|beyondcorp)\b",
        "Zero Trust Architecture",
        "STRATEGIC",
        "Security architecture approach. Useful for network security roles.",
    ),
    (
        r"\b(prometheus|grafana|opentelemetry|telemetry|datadog)\b",
        "Prometheus / Grafana",
        "STRATEGIC",
        "Monitoring stack. A small lab setup is good evidence.",
    ),
    (
        r"\b(llm telemetry|agent telemetry|eval-driven|ai agent|agentic)\b",
        "LLM & Agent Telemetry",
        "STRATEGIC",
        "Tracing and evaluation of LLM systems. A growing requirement.",
    ),
    (
        r"\b(service mesh|envoy|cilium)\b",
        "Service Mesh / Envoy",
        "STRATEGIC",
        "Service-to-service networking in cloud platforms.",
    ),
    (
        r"\b(kafka|rabbitmq|event streaming)\b",
        "Event Streaming (Kafka)",
        "STRATEGIC",
        "Asynchronous messaging for data and telemetry.",
    ),

    # 3. PARTIAL (often close to existing engineering skills)
    (
        r"\b(network automation|netmiko|paramiko|ansible|nornir|scapy)\b",
        "Network Automation",
        "PARTIAL",
        "Scripted device configuration. Close to Python and networking skills.",
    ),
    (
        r"\b(siem|splunk|suricata|zeek|snort|soc|incident response|threat hunting)\b",
        "SIEM / Threat Detection",
        "PARTIAL",
        "Log analysis and alerting. Close to packet analysis skills.",
    ),
    (
        r"\b(ci/cd|github actions|gitlab ci|jenkins|pipeline)\b",
        "CI/CD Automation",
        "PARTIAL",
        "Automated build and test pipelines. Quick to show with a public repository.",
    ),
    (
        r"\b(playwright|selenium|cypress|automated testing|qa automation)\b",
        "QA / Test Automation",
        "PARTIAL",
        "Test frameworks for UI, API and end-to-end checks. Quick to show with a small suite.",
    ),
    (
        r"\b(docker|containerization|containers)\b",
        "Docker / Containerization",
        "PARTIAL",
        "Container images and workflows. Quick to show with a Dockerfile.",
    ),
    (
        r"\b(terraform|iac|cloudformation)\b",
        "Infrastructure as Code",
        "PARTIAL",
        "Declarative infrastructure. A small example is good evidence.",
    ),
    (
        r"\b(aws|azure|gcp|cloud networking|vpc)\b",
        "Cloud Networking (AWS/Azure)",
        "PARTIAL",
        "Provider-specific networking. Close to general networking skills.",
    ),
    (
        r"\b(rest api|fastapi|flask|graphql|api design)\b",
        "API Integration",
        "PARTIAL",
        "API design and integration. Quick to show with a documented service.",
    ),
]


def classify_skill_gap(gap_text: str) -> Dict[str, Any]:
    """
    Classifies a raw skill gap string into MISSING, PARTIAL, or STRATEGIC.
    Returns a standardized dictionary.
    """
    if not gap_text or not isinstance(gap_text, str):
        return {
            "raw_text": "",
            "skill": "Technical Competency",
            "tier": "PARTIAL",
            "badge_class": "tier-partial",
            "description": "General domain knowledge development recommended.",
        }

    text_lower = gap_text.lower()

    # Match against taxonomy
    for pattern, skill_name, tier, description in TAXONOMY_RULES:
        if re.search(pattern, text_lower):
            badge_class = f"tier-{tier.lower()}"
            return {
                "raw_text": gap_text.strip(),
                "skill": skill_name,
                "tier": tier,
                "badge_class": badge_class,
                "description": description,
            }

    # Heuristics based on linguistic cues in stage 2 reasoning
    if any(k in text_lower for k in ["no direct", "no experience", "lack of", "lacks", "zero evidence", "missing", "phd"]):
        # Check if it sounds like a missing tool/language
        tier = "MISSING"
        badge_class = "tier-missing"
        description = "Core requirement without direct evidence in current resume."
    elif any(k in text_lower for k in ["limited", "partial", "weak", "needs more", "could strengthen", "relies on"]):
        tier = "PARTIAL"
        badge_class = "tier-partial"
        description = "Related foundation exists; needs focused production demonstration."
    elif any(k in text_lower for k in ["nice to have", "plus", "beneficial", "valuable", "strategic"]):
        tier = "STRATEGIC"
        badge_class = "tier-strategic"
        description = "Strategically valuable domain addition that elevates candidate standing."
    else:
        tier = "PARTIAL"
        badge_class = "tier-partial"
        description = "Domain experience to showcase in candidate interview prep."

    # Extract concise name from raw text
    skill_name = _extract_compact_name(gap_text)

    return {
        "raw_text": gap_text.strip(),
        "skill": skill_name,
        "tier": tier,
        "badge_class": badge_class,
        "description": description,
    }


def _extract_compact_name(raw_text: str) -> str:
    # Remove leading common prefixes
    cleaned = re.sub(
        r"^(lack of|no direct experience with|limited direct experience with|no demonstrated experience in|no demonstrated experience with|limited experience with|limited exposure to|lacks)\s+",
        "",
        raw_text,
        flags=re.IGNORECASE,
    ).strip()

    # Truncate to reasonable length if it's a long sentence
    if len(cleaned) > 36:
        # Check for colon or commas
        parts = re.split(r"[,;:\(]", cleaned)
        cleaned = parts[0].strip()
    return cleaned[:36].title()


def classify_gaps(gaps: List[str]) -> List[Dict[str, Any]]:
    """
    Classifies a list of raw gap strings.
    """
    results = []
    seen_skills = set()

    for g in gaps:
        if not g or not isinstance(g, str):
            continue
        classified = classify_skill_gap(g)
        key = classified["skill"].lower()
        if key not in seen_skills:
            seen_skills.add(key)
            results.append(classified)

    return results
