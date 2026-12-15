import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcps"))

from i2dw.dw_tools import DW_TOOLS, dw_get_ventas, dw_ventas_por_dimension


class ExposedDwToolsTests(unittest.TestCase):
    def test_raw_daily_sales_tool_is_not_exposed_to_the_model(self):
        self.assertNotIn(dw_get_ventas, DW_TOOLS)
        self.assertIn(dw_ventas_por_dimension, DW_TOOLS)


if __name__ == "__main__":
    unittest.main()
