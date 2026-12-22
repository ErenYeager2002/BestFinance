import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from agentscope.message import TextBlock, ThinkingBlock
from qwenpaw.providers.stream_progress import has_meaningful_stream_content
from qwenpaw.providers.retry_chat_model import RetryChatModel
from qwenpaw.app.routers.tool_calls import router


class ChatRegression(unittest.TestCase):
    def test_blank_text_is_not_progress(self):
        for block in [TextBlock(text=' \n'), ThinkingBlock(thinking=' \t'),
                      {'type':'text','text':' '}, {'type':'thinking','thinking':'\n'}]:
            self.assertFalse(has_meaningful_stream_content([block]))
        self.assertTrue(has_meaningful_stream_content([TextBlock(text='answer')]))
        self.assertTrue(has_meaningful_stream_content([{'type':'tool_call','name':'Bash'}]))

    def test_details_and_list_exclude_internal_callback(self):
        callback=lambda: None
        ctx=NS(tool_call_id='call',tool_name='Bash',session_id='session',agent_id='default',
               started_at=0,offload_deadline=None,kill_deadline=None,
               extra={'progress_sink':callback,'pid':123,'command':'echo ok'},offload_reason=None)
        entry=NS(ctx=ctx,status=NS(value='running'),end_state=None,force_cancelled=False)
        coordinator=NS(get=lambda _:entry,list_entries=lambda **kw:[entry],hooks={})
        app=FastAPI();app.include_router(router)
        app.state.app_services=NS(tool_coordinator=coordinator)
        with TestClient(app) as client:
            for path in ['/tool-calls/session/call','/tool-calls/session']:
                response=client.get(path)
                self.assertEqual(response.status_code,200)
                data=response.json();data=data['items'][0] if 'items' in data else data
                self.assertEqual(data['extra'],{'pid':123,'command':'echo ok'})
            self.assertEqual(client.get('/tool-calls/wrong/call').status_code,404)
        self.assertIs(ctx.extra['progress_sink'],callback)

    def test_wait_budget_keeps_first_phase_until_real_content(self):
        async def run():
            model=object.__new__(RetryChatModel)
            model._stream_first_content_timeout_override=None
            model._stream_idle_timeout_override=None
            values=iter([NS(content=[TextBlock(text=' ')],is_last=False),
                         NS(content=[TextBlock(text='ok')],is_last=False),
                         NS(content=[],is_last=True)])
            observed=[]
            async def next_chunk(*args):
                observed.append((args[4],args[5]));return next(values)
            model._next_stream_chunk=next_chunk
            model._close_stream_bounded=AsyncMock()
            limiter=NS(release=lambda:None,on_success=AsyncMock())
            async def stream():
                yield None
            with patch('qwenpaw.providers.retry_chat_model.EnvVarLoader.get_float',side_effect=lambda key,default,**kw:default):
                result=[x async for x in model._consume_stream_with_slot(stream(),limiter,0)]
            self.assertEqual(len(result),3)
            self.assertEqual(observed,[(120.0,'QWENPAW_LLM_STREAM_FIRST_CONTENT_TIMEOUT'),
                                       (120.0,'QWENPAW_LLM_STREAM_FIRST_CONTENT_TIMEOUT'),
                                       (120.0,'QWENPAW_LLM_STREAM_IDLE_TIMEOUT')])
        asyncio.run(run())


if __name__=='__main__': unittest.main()
