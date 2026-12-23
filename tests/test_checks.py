import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import beam_bending, bolt_tension, evaluate_strength_check, run_checks, shaft_torsion

MAT = {"name": "45钢", "yield_strength_mpa": 355, "tensile_strength_mpa": 600, "elastic_modulus_gpa": 210}


class StrengthCheckTests(unittest.TestCase):
    def test_shaft_torsion_stress_formula(self):
        r = shaft_torsion(MAT, torque_nm=100, diameter_mm=30, sf_req=1.5, keyway_factor=1.2)
        expected = 16 * 100 * 1000 / (math.pi * 30 ** 3) * 1.2
        self.assertAlmostEqual(r.calculated_stress, round(expected, 2))
        self.assertEqual(r.formula, "τ=16T/(πd³)·K")
        self.assertEqual(r.part_type, "轴")
        self.assertIn("键槽", r.note)
        self.assertTrue(math.isfinite(r.safety_factor))

    def test_shaft_torsion_rejects_bad_diameter(self):
        r = shaft_torsion(MAT, 100, 0)
        self.assertFalse(r.passed)
        self.assertEqual(r.note, "直径必须大于0")
        self.assertEqual(r.calculated_stress, 0)

    def test_missing_strength_returns_failure(self):
        r = shaft_torsion({"name": "无数据"}, 100, 30)
        self.assertFalse(r.passed)
        self.assertEqual(r.note, "材料缺少强度参数")
        self.assertEqual(bolt_tension({"name": "无数据"}, 1000, 10).note, "材料缺少强度参数")
        self.assertEqual(beam_bending({"name": "无数据"}, 1000, 1000, 1000).note, "材料缺少强度参数")

    def test_bolt_tension_stress_formula(self):
        r = bolt_tension(MAT, axial_load_n=10000, diameter_mm=12)
        area = math.pi / 4 * (12 * 0.75) ** 2
        self.assertAlmostEqual(r.calculated_stress, round(10000 / area, 2))
        self.assertEqual(r.formula, "σ=F/A_eff, A_eff=π/4·(0.75d)²")
        self.assertEqual(r.part_type, "螺栓")
        self.assertEqual(r.check_item, "轴向拉伸强度")
        self.assertIn("未考虑预紧力", r.note)
        self.assertEqual(bolt_tension(MAT, 10000, 0).note, "直径必须大于0")

    def test_beam_bending_stress_formula(self):
        r = beam_bending(MAT, load_n=2000, span_mm=1000, section_modulus_mm3=5000.0)
        expected = (2000 * 1000 / 4.0) / 5000.0
        self.assertAlmostEqual(r.calculated_stress, round(expected, 2))
        self.assertEqual(r.formula, "σ=M/W, M=F·L/4")
        self.assertEqual(r.part_type, "梁/连杆")
        self.assertIn("简支梁", r.note)

    def test_beam_bending_rejects_bad_inputs(self):
        self.assertEqual(beam_bending(MAT, 1000, 0, 5000).note, "跨度或抗弯模量必须大于0")
        self.assertEqual(beam_bending(MAT, 1000, 1000, 0).note, "跨度或抗弯模量必须大于0")

    def test_beam_bending_boundary_counts_required_factor_once(self):
        mat = {"name": "边界材料", "yield_strength_mpa": 300}
        r = beam_bending(mat, load_n=600, span_mm=1000, section_modulus_mm3=1000.0, sf_req=2.0)
        self.assertEqual(r.calculated_stress, 150.0)
        self.assertEqual(r.allowable_stress, 150.0)
        self.assertEqual(r.safety_factor, 2.0)
        self.assertTrue(r.passed)
        r2 = beam_bending(mat, load_n=1200, span_mm=1000, section_modulus_mm3=1000.0, sf_req=2.0)
        self.assertEqual(r2.safety_factor, 1.0)
        self.assertFalse(r2.passed)

    def test_shaft_torsion_safety_factor_is_actual_not_divided_again(self):
        mat = {"name": "调质钢", "yield_strength_mpa": 355}
        tau_target, d = 88.75, 30
        torque_nm = tau_target * math.pi * d ** 3 / 16 / 1000.0
        r = shaft_torsion(mat, torque_nm, d, sf_req=1.5, keyway_factor=1.0)
        self.assertAlmostEqual(r.calculated_stress, 88.75, places=2)
        self.assertAlmostEqual(r.safety_factor, 2.0, places=2)
        self.assertAlmostEqual(r.allowable_stress, round(0.5 * 355 / 1.5, 2), places=2)
        self.assertTrue(r.passed)

    def test_bolt_tension_safety_factor_is_actual(self):
        r = bolt_tension(MAT, axial_load_n=10000, diameter_mm=12, sf_req=2.0)
        area = math.pi / 4 * (12 * 0.75) ** 2
        sig = 10000 / area
        self.assertAlmostEqual(r.allowable_stress, round(355 / 2.0, 2), places=2)
        self.assertAlmostEqual(r.safety_factor, round(355 / sig, 2), places=2)
        self.assertEqual(r.passed, 355 / sig >= 2.0)

    def test_tensile_fallback_basis_used_for_allowable_and_sf(self):
        mat = {"name": "仅抗拉", "tensile_strength_mpa": 500}
        r = bolt_tension(mat, axial_load_n=10000, diameter_mm=12, sf_req=2.0)
        area = math.pi / 4 * (12 * 0.75) ** 2
        sig = 10000 / area
        self.assertAlmostEqual(r.allowable_stress, 100.0, places=2)
        self.assertAlmostEqual(r.safety_factor, round(200 / sig, 2), places=2)
        self.assertEqual(r.passed, 200 / sig >= 2.0)

    def test_pass_flag_matches_stress_vs_allowable(self):
        for sf_req in (1.0, 1.5, 2.0, 4.0):
            for scale in (0.5, 1.0, 1.5, 3.0):
                bolts = bolt_tension(MAT, 10000 * scale, 12, sf_req=sf_req)
                self.assertEqual(bolts.passed, bolts.calculated_stress <= bolts.allowable_stress + 0.01,
                                 (sf_req, scale, bolts))
                beams = beam_bending(MAT, 2000 * scale, 1000, 5000, sf_req=sf_req)
                self.assertEqual(beams.passed, beams.calculated_stress <= beams.allowable_stress + 0.01,
                                 (sf_req, scale, beams))

    def test_run_checks_dispatches_all_types(self):
        out = run_checks(MAT, [
            {"type": "shaft_torsion", "torque_nm": 50, "diameter_mm": 25},
            {"type": "bolt_tension", "axial_load_n": 5000, "diameter_mm": 10},
            {"type": "beam_bending", "load_n": 1000, "span_mm": 800, "section_modulus_mm3": 4000},
            {"type": "unknown"},
        ])
        self.assertEqual([c.part_type for c in out], ["轴", "螺栓", "梁/连杆"])
        self.assertEqual([c.formula for c in out][0], "τ=16T/(πd³)·K")

    def test_strength_check_status_not_checked_when_not_requested(self):
        sc = evaluate_strength_check(MAT, None, {"strength_basis": "yield"})
        self.assertEqual(sc["status"], "未校核")
        self.assertEqual(sc["missing"], [])

    def test_strength_check_missing_inputs_reported(self):
        sc = evaluate_strength_check(MAT, {"type": "shaft_torsion", "torque_nm": "", "diameter_mm": "30",
                                           "safety_factor_req": "1.5"}, {"strength_basis": "yield"})
        self.assertEqual(sc["status"], "未校核")
        self.assertIn("扭矩", sc["missing"])
        sc2 = evaluate_strength_check(MAT, {"type": "beam_bending", "load_n": 1000, "span_mm": 1000,
                                             "section_modulus_mm3": "", "safety_factor_req": 1.5})
        self.assertEqual(sc2["status"], "未校核")
        self.assertIn("抗弯截面模量", sc2["missing"])

    def test_strength_check_threshold_pass_fail_and_missing_material_data(self):
        profile = {"strength_basis": "yield"}
        self.assertEqual(evaluate_strength_check(MAT, {"min_strength_mpa": 355}, profile)["status"], "合格")
        self.assertEqual(evaluate_strength_check(MAT, {"min_strength_mpa": 400}, profile)["status"], "不合格")
        no_yield = {"name": "仅抗拉", "tensile_strength_mpa": 600}
        sc = evaluate_strength_check(no_yield, {"min_strength_mpa": 300}, profile)
        self.assertEqual(sc["status"], "未校核")
        self.assertIn("材料屈服强度", sc["missing"])

    def test_strength_check_type_pass_fail(self):
        profile = {"strength_basis": "yield"}
        passed = evaluate_strength_check(MAT, {"type": "shaft_torsion", "torque_nm": 50, "diameter_mm": 30,
                                               "safety_factor_req": 1.5, "keyway_factor": 1.3}, profile)
        self.assertEqual(passed["status"], "合格")
        failed = evaluate_strength_check(MAT, {"type": "shaft_torsion", "torque_nm": 50000, "diameter_mm": 30,
                                               "safety_factor_req": 1.5, "keyway_factor": 1.3}, profile)
        self.assertEqual(failed["status"], "不合格")
        missing_mat = evaluate_strength_check({"name": "无数据"}, {"type": "bolt_tension", "axial_load_n": 1000,
                                                                  "diameter_mm": 10, "safety_factor_req": 1.5}, profile)
        self.assertEqual(missing_mat["status"], "未校核")
        self.assertIn("材料强度数据", missing_mat["missing"])


if __name__ == "__main__":
    unittest.main()
