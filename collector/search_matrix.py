"""
Search Matrix Generator for Layer 1 Discovery.

Combines Target Countries (in strict priority: NL > DE > BE > DK > SE > IT)
with Career Track Clusters to produce structured, prioritized discovery queries.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional

from collector.target_markets import (
    COUNTRY_TO_ISO2,
    TARGET_COUNTRY_PRIORITIES,
    get_target_countries_in_priority_order,
)
from collector.taxonomy import CAREER_SEARCH_CLUSTERS, SearchCluster, get_search_clusters


@dataclass
class DiscoveryQuery:
    country: str
    country_iso: str
    priority_rank: int
    cluster_id: str
    query_term: str

    @property
    def display_str(self) -> str:
        return f"'{self.query_term}' in {self.country} (Rank {self.priority_rank})"


class SearchMatrix:
    """
    Generates prioritized discovery queries across the 6 target markets
    with dominant allocation to the Netherlands (Rank 1).
    """

    def __init__(
        self,
        countries: Optional[List[str]] = None,
        clusters: Optional[List[SearchCluster]] = None,
        nl_query_multiplier: int = 2,
    ):
        requested = get_target_countries_in_priority_order() if countries is None else countries
        self.countries = [c for c in get_target_countries_in_priority_order() if c in requested]
        self.clusters = clusters or get_search_clusters()
        self.nl_query_multiplier = nl_query_multiplier

    def generate_queries(
        self,
        max_total_queries: Optional[int] = None,
        netherlands_first: bool = True,
    ) -> List[DiscoveryQuery]:
        """
        Generates a list of DiscoveryQuery objects.
        If netherlands_first is True, all Netherlands queries are ordered first,
        followed by Germany, Belgium, Denmark, Sweden, and Italy.
        """
        queries_by_country: Dict[str, List[DiscoveryQuery]] = {c: [] for c in self.countries}

        for country in self.countries:
            iso = COUNTRY_TO_ISO2.get(country, "")
            rank = TARGET_COUNTRY_PRIORITIES.get(country, 99)

            # Round-robin cluster terms: small runs still span all career tracks.
            term_limit = max((len(c.primary_queries) for c in self.clusters), default=0) if country == "Netherlands" else 2
            for term_index in range(term_limit):
                for cluster in self.clusters:
                    if term_index >= len(cluster.primary_queries):
                        continue
                    queries_by_country[country].append(DiscoveryQuery(
                        country=country, country_iso=iso, priority_rank=rank,
                        cluster_id=cluster.cluster_id, query_term=cluster.primary_queries[term_index],
                    ))

        # Assemble result respecting Netherlands priority
        ordered_queries: List[DiscoveryQuery] = []
        if netherlands_first and "Netherlands" in queries_by_country:
            ordered_queries.extend(queries_by_country["Netherlands"])

        for country in self.countries:
            if netherlands_first and country == "Netherlands":
                continue
            ordered_queries.extend(queries_by_country.get(country, []))

        if max_total_queries and max_total_queries > 0:
            return ordered_queries[:max_total_queries]

        return ordered_queries
