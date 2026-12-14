"""Public recovery deadline contract; imports only, no devices or user state."""
import unittest
from motedeck.app_chromecast_voice import _GATT_CONNECT_TIMEOUT_SECONDS

class GattDeadlineContractTests(unittest.TestCase):
    def test_connect_deadline_is_five_seconds(self):
        self.assertEqual(_GATT_CONNECT_TIMEOUT_SECONDS, 5.0)
