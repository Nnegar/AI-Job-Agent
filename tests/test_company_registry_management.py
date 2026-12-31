"""
Unit and integration tests for Company Registry Management, Pagination,
and Active Monitoring Pool constraints.
"""

import os
import sqlite3
import tempfile
import unittest

from database.company_repository import CompanyRepository


class TestCompanyRegistryManagement(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_jobs.db")
        # Initialize repo (auto-creates tables via _ensure_tables)
        self.repo = CompanyRepository(db_path=self.db_path)

    def tearDown(self):
        self.repo.close()
        self.temp_dir.cleanup()

    def _seed_companies(self, count: int, default_status: str = "monitoring_candidate"):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        for i in range(1, count + 1):
            cursor.execute("""
                INSERT INTO companies (
                    id, name, normalized_name, slug, primary_country,
                    monitoring_status, qualification_category, monitoring_priority
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                i,
                f"Company {i:03d}",
                f"company {i:03d}",
                f"company-{i:03d}",
                "Netherlands" if i % 2 == 1 else "Germany",
                default_status,
                "A",
                50 + (i % 20),
            ))
        conn.commit()
        conn.close()

    def test_a_single_company_activation_targets_exact_id(self):
        """Test A: Activating company ID 5 only affects ID 5, and keeps stable deterministic ordering."""
        self._seed_companies(10, default_status="paused")

        # Activate company ID 5
        self.repo.update_monitoring_status(company_id=5, new_status="active_monitoring")

        comp5 = self.repo.get_company_by_id(5)
        self.assertIsNotNone(comp5)
        self.assertEqual(comp5["monitoring_status"], "active_monitoring")

        # Verify other companies (e.g. ID 1 and 6) remain paused
        comp1 = self.repo.get_company_by_id(1)
        comp6 = self.repo.get_company_by_id(6)
        self.assertEqual(comp1["monitoring_status"], "paused")
        self.assertEqual(comp6["monitoring_status"], "paused")

        # Verify ordering: ID 1 is still first on the page
        companies, total = self.repo.get_companies(limit=10, offset=0)
        self.assertEqual(total, 10)
        self.assertEqual(companies[0]["id"], 1)
        self.assertEqual(companies[4]["id"], 5)
        self.assertEqual(companies[4]["monitoring_status"], "active_monitoring")

    def test_b_single_company_deactivation_targets_exact_id(self):
        """Test B: Deactivating company ID 5 changes only ID 5; first row remains unchanged."""
        self._seed_companies(10, default_status="paused")
        self.repo.update_monitoring_status(company_id=5, new_status="active_monitoring")

        # Now deactivate ID 5
        self.repo.update_monitoring_status(company_id=5, new_status="paused")
        comp5 = self.repo.get_company_by_id(5)
        self.assertEqual(comp5["monitoring_status"], "paused")

        # Row 1 is still ID 1
        companies, _ = self.repo.get_companies(limit=10, offset=0)
        self.assertEqual(companies[0]["id"], 1)

    def test_c_bulk_activation_selected(self):
        """Test C: Bulk activate selected companies [2, 4, 6] activates all 3."""
        self._seed_companies(10, default_status="paused")
        res = self.repo.update_bulk_monitoring_status([2, 4, 6], "active_monitoring")

        self.assertTrue(res["success"])
        self.assertEqual(res["activated_count"], 3)
        self.assertEqual(res["activated_ids"], [2, 4, 6])
        self.assertEqual(self.repo.count_active_companies(), 3)

    def test_d_bulk_deactivation_selected(self):
        """Test D: Bulk deactivate selected companies [2, 4] pauses them; ID 6 remains active."""
        self._seed_companies(10, default_status="paused")
        self.repo.update_bulk_monitoring_status([2, 4, 6], "active_monitoring")

        res = self.repo.update_bulk_monitoring_status([2, 4], "paused")
        self.assertTrue(res["success"])
        self.assertEqual(res["deactivated_count"], 2)
        self.assertEqual(res["deactivated_ids"], [2, 4])

        self.assertEqual(self.repo.get_company_by_id(2)["monitoring_status"], "paused")
        self.assertEqual(self.repo.get_company_by_id(4)["monitoring_status"], "paused")
        self.assertEqual(self.repo.get_company_by_id(6)["monitoring_status"], "active_monitoring")
        self.assertEqual(self.repo.count_active_companies(), 1)

    def test_e_41st_activation_attempt_blocked_at_40(self):
        """Test E: 41st activation attempt is blocked when 40 are active."""
        # Seed 45 companies, set 40 to active
        self._seed_companies(45, default_status="paused")
        first_40_ids = list(range(1, 41))
        self.repo.update_bulk_monitoring_status(first_40_ids, "active_monitoring")
        self.assertEqual(self.repo.count_active_companies(), 40)

        # 1. Attempt single activation of 41st company (ID 41)
        with self.assertRaises(ValueError) as ctx:
            self.repo.update_monitoring_status(company_id=41, new_status="active_monitoring")
        self.assertIn("maximum active monitoring capacity (40) reached", str(ctx.exception))

        # 2. Attempt bulk activation of IDs [41, 42]
        res = self.repo.update_bulk_monitoring_status([41, 42], "active_monitoring")
        self.assertFalse(res["success"])
        self.assertEqual(res["activated_count"], 0)
        self.assertEqual(res["pending_count"], 2)
        self.assertIn(41, res["pending_ids"])
        self.assertIn(42, res["pending_ids"])

        # Active count is strictly preserved at 40
        self.assertEqual(self.repo.count_active_companies(), 40)

    def test_f_bulk_activation_partial_capacity(self):
        """Test F: If 38 are active and 5 are selected, exactly 2 are activated and 3 left pending."""
        self._seed_companies(45, default_status="paused")
        first_38_ids = list(range(1, 39))
        self.repo.update_bulk_monitoring_status(first_38_ids, "active_monitoring")
        self.assertEqual(self.repo.count_active_companies(), 38)

        # Select 5 companies: IDs 39, 40, 41, 42, 43
        res = self.repo.update_bulk_monitoring_status([39, 40, 41, 42, 43], "active_monitoring")
        self.assertEqual(res["activated_count"], 2)
        self.assertEqual(res["pending_count"], 3)
        self.assertEqual(res["activated_ids"], [39, 40])
        self.assertEqual(res["pending_ids"], [41, 42, 43])

        # Active count reached 40 exactly
        self.assertEqual(self.repo.count_active_companies(), 40)

    def test_g_pagination_stability_and_zero_row_hopping(self):
        """Test G: 88 companies paginated at 40/page. Mutating Page 2 does NOT hop rows."""
        self._seed_companies(88, default_status="paused")

        # Page 1: 1-40 (offset 0)
        p1, total = self.repo.get_companies(limit=40, offset=0)
        self.assertEqual(total, 88)
        self.assertEqual(len(p1), 40)
        self.assertEqual([c["id"] for c in p1], list(range(1, 41)))

        # Page 2: 41-80 (offset 40)
        p2, _ = self.repo.get_companies(limit=40, offset=40)
        self.assertEqual(len(p2), 40)
        self.assertEqual([c["id"] for c in p2], list(range(41, 81)))

        # Page 3: 81-88 (offset 80)
        p3, _ = self.repo.get_companies(limit=40, offset=80)
        self.assertEqual(len(p3), 8)
        self.assertEqual([c["id"] for c in p3], list(range(81, 89)))

        # Now activate company ID 55 on Page 2
        self.repo.update_monitoring_status(company_id=55, new_status="active_monitoring")

        # Re-fetch Page 1: Must remain completely stable, IDs 1-40!
        p1_after, _ = self.repo.get_companies(limit=40, offset=0)
        self.assertEqual([c["id"] for c in p1_after], list(range(1, 41)))
        self.assertNotIn(55, [c["id"] for c in p1_after])

        # Re-fetch Page 2: Company 55 is still at index 14 (55 - 41 = 14) with updated status
        p2_after, _ = self.repo.get_companies(limit=40, offset=40)
        self.assertEqual([c["id"] for c in p2_after], list(range(41, 81)))
        self.assertEqual(p2_after[14]["id"], 55)
        self.assertEqual(p2_after[14]["monitoring_status"], "active_monitoring")

    def test_h_preexisting_invalid_pool_preservation_and_reporting(self):
        """Test H: If DB has 41 active companies, preserve all 41 and report inconsistency."""
        self._seed_companies(45, default_status="paused")
        # Force insert/update 41 active companies directly
        conn = sqlite3.connect(self.db_path)
        conn.cursor().execute("UPDATE companies SET monitoring_status='active_monitoring' WHERE id <= 41")
        conn.commit()
        conn.close()

        stats = self.repo.get_stats()
        self.assertEqual(stats["active_monitoring_count"], 41)
        self.assertTrue(stats["active_pool_inconsistency"])
        self.assertEqual(stats["active_pool_inconsistency_count"], 1)

        # All 41 active companies are preserved (no arbitrary deactivation)
        self.assertEqual(self.repo.count_active_companies(), 41)

        # Attempting to activate ID 42 is blocked
        with self.assertRaises(ValueError):
            self.repo.update_monitoring_status(company_id=42, new_status="active_monitoring")

        # Once user deactivates one company (e.g. ID 41), pool returns to valid capacity (40)
        self.repo.update_monitoring_status(company_id=41, new_status="paused")
        new_stats = self.repo.get_stats()
        self.assertEqual(new_stats["active_monitoring_count"], 40)
        self.assertFalse(new_stats["active_pool_inconsistency"])
        self.assertEqual(new_stats["active_pool_inconsistency_count"], 0)


if __name__ == "__main__":
    unittest.main()
