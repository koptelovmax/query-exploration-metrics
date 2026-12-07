import unittest
from query_features import sql_features, sparql_features, cypher_features
from features_config import load


class Extractors(unittest.TestCase):
    def test_text_filter_in_three_languages(self):
        cases = [
            (sql_features, "SELECT name FROM users WHERE city = 'Paris'"),
            (sparql_features, 'SELECT ?s WHERE { ?s <http://example.org/city> ?v . FILTER(?v = "Paris") }'),
            (cypher_features, "MATCH (n:Person) WHERE n.city = 'Paris' RETURN n.name"),
        ]
        plan = load()
        for extract, query in cases:
            with self.subTest(language=extract.__name__):
                result = plan.valeurs(extract(query))
                self.assertEqual(len(result), len(plan.noms))
                self.assertEqual(result['filtered_attributes_by_literal_type.text'], 1)
                self.assertEqual(result['projection_width'], 1)


if __name__ == '__main__':
    unittest.main()
