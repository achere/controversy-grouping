import unittest

import numpy as np

import source


class SimilarityTest(unittest.TestCase):
    def test_cosine_of_unnormalised_vectors(self):
        sim = source.similarity([np.array([3.0, 4.0]), np.array([8.0, 6.0])])
        np.testing.assert_allclose(sim, [[1.0, 0.96], [0.96, 1.0]])

    def test_a_missing_vector_gives_no_matrix(self):
        self.assertIsNone(source.similarity([np.array([1.0, 0.0]), None]))


if __name__ == "__main__":
    unittest.main()
