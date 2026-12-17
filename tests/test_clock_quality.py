"""Fault-injection checks for the observed suspended/stale benchmark clock bug."""
import importlib.util
from pathlib import Path
import unittest
spec=importlib.util.spec_from_file_location('benchmark_v5',Path(__file__).resolve().parents[1]/'scripts/benchmark_v5.py')
benchmark=importlib.util.module_from_spec(spec);spec.loader.exec_module(benchmark)
class ClockQualityTests(unittest.TestCase):
    def test_small_offset_and_bounded_round_trip(self):
        self.assertAlmostEqual(benchmark.checked_clock_sample(100,100.02,.02,100.015),.005)
    def test_host_suspend_during_round_trip_is_rejected(self):
        with self.assertRaises(ValueError):benchmark.checked_clock_sample(100,2600.02,.02,100.01)
    def test_large_worker_clock_skew_is_rejected(self):
        with self.assertRaises(ValueError):benchmark.checked_clock_sample(2000,2000.02,.02,740.52)
    def test_slow_stale_reply_is_rejected_even_if_midpoint_matches(self):
        with self.assertRaises(ValueError):benchmark.checked_clock_sample(100,100.7,.7,100.35)
    def test_uninterrupted_trial_elapsed(self):
        self.assertAlmostEqual(benchmark.checked_trial_elapsed(100,20,124.01,44),.01)
    def test_pause_after_last_observation_is_rejected(self):
        with self.assertRaises(ValueError):benchmark.checked_trial_elapsed(100,20,1924,44)
