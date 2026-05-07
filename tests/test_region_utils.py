import unittest

from region_utils import EU_27, all_hierarchy_countries, countries_for_macro, countries_for_subregion


class RegionUtilsTests(unittest.TestCase):
    def test_dach_subregion_is_exact(self):
        self.assertEqual(countries_for_subregion("Europe", "DACH"), {"DE", "AT", "CH"})

    def test_europe_contains_all_eu_27(self):
        self.assertTrue(EU_27.issubset(countries_for_macro("Europe")))

    def test_required_non_europe_regions_are_available(self):
        countries = all_hierarchy_countries()

        self.assertTrue({"BR", "MX", "AR", "CL", "CO", "PE", "UY"}.issubset(countries))
        self.assertTrue({"MY", "TH", "VN", "PH", "ID"}.issubset(countries))
        self.assertTrue({"IN", "PK", "BD", "LK"}.issubset(countries))
        self.assertTrue({"NG", "GH", "CI", "SN", "KE", "TZ", "UG", "RW", "ET"}.issubset(countries))


if __name__ == "__main__":
    unittest.main()
