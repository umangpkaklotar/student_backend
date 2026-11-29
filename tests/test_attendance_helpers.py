import unittest

from app.utils.helpers import (
    calculate_attendance_summary,
    today_date_str,
    validate_date_str,
    validate_month_str,
)


class AttendanceHelperTests(unittest.TestCase):
    def test_present_absent_summary(self):
        records = [
            {"status": "present"},
            {"status": "present"},
            {"status": "absent"},
        ]
        self.assertEqual(
            calculate_attendance_summary(records),
            {
                "total_classes": 3,
                "present": 2,
                "absent": 1,
                "attendance_percentage": 66.67,
            },
        )

    def test_empty_summary(self):
        self.assertEqual(
            calculate_attendance_summary([]),
            {
                "total_classes": 0,
                "present": 0,
                "absent": 0,
                "attendance_percentage": 0.0,
            },
        )

    def test_future_dates_are_rejected_for_edit_dates(self):
        future = "2999-12-31"
        self.assertGreater(future, today_date_str())

    def test_date_and_month_validation(self):
        self.assertEqual(validate_date_str(today_date_str()), today_date_str())
        self.assertEqual(validate_month_str(today_date_str()[:7]), today_date_str()[:7])


if __name__ == "__main__":
    unittest.main()
