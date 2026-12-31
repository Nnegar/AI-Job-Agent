"""
Career-Track Search Taxonomy for Layer 1 Discovery.

Defines the 4 core search clusters with primary query terms, title variations,
and matching synonyms. Configurable and extensible.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set


@dataclass
class SearchCluster:
    cluster_id: str
    display_name: str
    primary_queries: List[str]
    title_synonyms: List[str]
    keywords: List[str] = field(default_factory=list)


CAREER_SEARCH_CLUSTERS: Dict[str, SearchCluster] = {
    "quality_engineering": SearchCluster(
        cluster_id="quality_engineering",
        display_name="Quality Engineering & Test Automation",
        primary_queries=[
            "QA automation engineer",
            "test automation engineer",
            "quality engineer",
            "SDET",
            "software test engineer",
        ],
        title_synonyms=[
            "QA Engineer",
            "Quality Engineer",
            "Software Quality Engineer",
            "Test Engineer",
            "Test Automation Engineer",
            "QA Automation Engineer",
            "Automation Tester",
            "SDET",
            "API Test Engineer",
            "Integration Test Engineer",
            "Validation Engineer",
            "Verification Engineer",
            "Systems Test Engineer",
        ],
        keywords=[
            "pytest", "playwright", "selenium", "cypress", "automation",
            "api testing", "ci/cd", "regression testing", "postman"
        ],
    ),
    "telecom_networking": SearchCluster(
        cluster_id="telecom_networking",
        display_name="Telecom & Network Engineering",
        primary_queries=[
            "network engineer",
            "telecom engineer",
            "network automation engineer",
            "5G engineer",
            "RAN engineer",
        ],
        title_synonyms=[
            "Telecom Engineer",
            "Network Engineer",
            "IP Network Engineer",
            "Network Automation Engineer",
            "Network DevOps",
            "5G Engineer",
            "4G/5G Engineer",
            "RAN Engineer",
            "RAN Optimization Engineer",
            "Wireless Engineer",
            "RF Test Engineer",
            "Network Performance Engineer",
            "Network Intelligence",
        ],
        keywords=[
            "5g", "ran", "routing", "bgp", "mpls", "cisco", "juniper",
            "network automation", "telecom", "wireless", "packet core"
        ],
    ),
    "cybersecurity": SearchCluster(
        cluster_id="cybersecurity",
        display_name="Cybersecurity Engineering",
        primary_queries=[
            "cybersecurity engineer",
            "security engineer",
            "network security engineer",
            "SOC analyst",
            "security automation engineer",
        ],
        title_synonyms=[
            "Cybersecurity Engineer",
            "Security Engineer",
            "Information Security Engineer",
            "Network Security Engineer",
            "Security Automation Engineer",
            "SOC Analyst",
            "Security Operations Engineer",
            "Vulnerability Analyst",
            "Application Security",
            "Security Testing",
        ],
        keywords=[
            "siem", "soc", "vulnerability", "incident response", "firewall",
            "penetration testing", "network security", "secops", "wireshark"
        ],
    ),
    "secondary_technical": SearchCluster(
        cluster_id="secondary_technical",
        display_name="Secondary Technical Tracks (Embedded, IoT, Telecom AI)",
        primary_queries=[
            "embedded engineer",
            "IoT engineer",
            "firmware engineer",
            "systems integration engineer",
        ],
        title_synonyms=[
            "Embedded Systems Engineer",
            "Firmware Engineer",
            "IoT Engineer",
            "Connectivity Engineer",
            "Systems Integration Engineer",
            "Hardware-Software Test Engineer",
            "Network Data Scientist",
            "AI Engineer Telecom",
        ],
        keywords=[
            "embedded linux", "firmware", "c++", "iot", "mqtt", "rtos",
            "microcontroller", "hardware integration", "edge ai"
        ],
    ),
}


def get_search_clusters() -> List[SearchCluster]:
    """Returns all 4 search clusters."""
    return list(CAREER_SEARCH_CLUSTERS.values())


def get_cluster(cluster_id: str) -> Optional[SearchCluster]:
    """Retrieves cluster by id."""
    return CAREER_SEARCH_CLUSTERS.get(cluster_id)
