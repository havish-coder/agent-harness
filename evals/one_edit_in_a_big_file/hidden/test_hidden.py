import unittest

import shapes

NAMES = ['circle_area', 'circle_edge', 'circle_scale', 'circle_label', 'square_area', 'square_edge', 'square_scale', 'square_label', 'triangle_area', 'triangle_edge', 'triangle_scale', 'triangle_label', 'cube_area', 'cube_edge', 'cube_scale', 'cube_label', 'sphere_area', 'sphere_edge', 'sphere_scale', 'sphere_label', 'cone_area', 'cone_edge', 'cone_scale', 'cone_label', 'ring_area', 'ring_edge', 'ring_scale', 'ring_label', 'prism_area', 'prism_edge', 'prism_scale', 'prism_label', 'torus_area', 'torus_edge', 'torus_scale', 'torus_label', 'wedge_area', 'wedge_edge', 'wedge_scale', 'wedge_label']


class Hidden(unittest.TestCase):
    def test_every_function(self):
        for n, name in enumerate(NAMES, 1):
            want = {"area": 9 * n, "edge": 3 + n, "scale": 3 * n, "label": f"{name}:3"}[name.split("_")[1]]
            self.assertEqual(getattr(shapes, name)(3), want, name)
