import unittest
from field_validation import fit_and_verify, pixel_ndvi


class FieldValidationTests(unittest.TestCase):
    def pair(self, plot, split, fraction, ndvi):
        return {"plot_id":plot,"split":split,"reference":fraction,"ndvi":ndvi,"vegetation":"草本"}

    def test_independent_holdout(self):
        data=[self.pair("a","calibration",0,.1), self.pair("a","calibration",1,.7),
              self.pair("b","validation",.5,.4)]
        self.assertAlmostEqual(fit_and_verify(data)["mae_pp"],0)
        data[-1]["plot_id"]="a"
        with self.assertRaises(ValueError):
            fit_and_verify(data)

    def test_sample_uses_geographic_pixel(self):
        grid={"layers":{"ndvi":[[[.2,None]]]},"corners":[[[0,1],[1,1],[2,1]],[[0,0],[1,0],[2,0]]]}
        self.assertEqual(pixel_ndvi(grid,.5,.3), .2)
        self.assertIsNone(pixel_ndvi(grid,1.5,.3))
