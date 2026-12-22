import tempfile
import unittest
from pathlib import Path
from decimal import Decimal
import httpx
from qwenpaw.hub.official_pricing import OfficialPricing, calculate_cost, parse_step_prices

PAGE = """# API 定价
API 调用按实际用量计费，单价以人民币计价。
## 文本与多模态模型
<Note>step-5-preview 价格将于明天调整，老用户保留原价。</Note>
单位：元／百万 tokens。
| Model ID | 输入价格（缓存未命中） | 输入价格（缓存命中） | 输出价格 |
| --- | --- | --- | --- |
| `step-3.7-flash` | 1.35 | 0.27 | 8.1 |
| `step-5-preview` | 7 | 0.70 | 20 |
## 语音模型
| `voice-model` | 1 | 2 | 3 |
"""

class PricingTest(unittest.IsolatedAsyncioTestCase):
    def test_exact_cache_arithmetic_and_fail_closed(self):
        prices=parse_step_prices(PAGE)
        self.assertEqual(set(prices), {"step-3.7-flash"})
        row=dict(prompt_tokens=1000000,completion_tokens=100000,cache_read_tokens=200000,
                 cache_write_tokens=0,cache_eligible_input_tokens=1000000,cache_observed_calls=2,call_count=2)
        self.assertEqual(calculate_cost(row,prices["step-3.7-flash"]), Decimal("1.944"))
        for change in [dict(cache_observed_calls=1),dict(cache_write_tokens=10),dict(cache_read_tokens=1000001),dict(cache_eligible_input_tokens=0)]:
            self.assertIsNone(calculate_cost({**row,**change},prices["step-3.7-flash"]))
        self.assertEqual(parse_step_prices('<html>unavailable</html>'),{})

    async def test_official_fetch_unknown_and_peak_time_are_blank(self):
        calls=[]
        def handler(request):
            calls.append(str(request.url));return httpx.Response(200,text=PAGE)
        with tempfile.TemporaryDirectory() as d:
            service=OfficialPricing(Path(d),transport=httpx.MockTransport(handler))
            row=dict(provider_id="stepfun",model="step-3.7-flash",prompt_tokens=1000000,
                     completion_tokens=100000,cache_read_tokens=200000,cache_write_tokens=0,
                     cache_eligible_input_tokens=1000000,cache_observed_calls=1,call_count=1)
            data=await service.attach([row,{**row,"model":"invented"},{**row,"provider_id":"unknown"},
                                       {**row,"provider_id":"deepseek","model":"deepseek-flash"}])
            self.assertEqual(data[0]["official_cost"]["amount"],"1.944")
            self.assertTrue(all("official_cost" not in r for r in data[1:]))
            await service.attach([row]);self.assertEqual(len(calls),1)
            self.assertEqual(calls[0],"https://platform.stepfun.com/docs/zh/guides/pricing/details.md")

    async def test_price_failure_keeps_tokens_without_money(self):
        with tempfile.TemporaryDirectory() as d:
            service=OfficialPricing(Path(d),transport=httpx.MockTransport(lambda r:httpx.Response(503)))
            row={"provider_id":"stepfun","model":"step-3.7-flash","prompt_tokens":17}
            self.assertEqual(await service.attach([row]),[row])
