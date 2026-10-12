import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ResourceManagement from "./ResourceManagement";

vi.mock("../Settings/Agents", () => ({ default: () => <div>管理员智能体维护</div> }));
vi.mock("../Settings/SkillPool", () => ({ default: () => <div>管理员技能维护</div> }));
vi.mock("../../api/config", () => ({ getApiToken: () => "fixture-token", getApiUrl: (path: string) => `/api${path}` }));
const user = { user_id:"employee",username:"测试用户",role:"user" as const,disabled:false,created_at:"",updated_at:"" };
const snapshot = { administrator:false, assignment:{ agents:["agent-a"],skills:["skill-a"],revision:3 },catalog:{ agents:[{ id:"agent-a",name:"已分配智能体",description:"",owner:"admin",available:true },{ id:"agent-b",name:"待分配智能体",description:"",owner:"admin",available:true }],skills:[{ id:"skill-a",name:"应收合并",description:"",owner:"admin" }] } };
const fetchMock=vi.fn();
beforeEach(() => { fetchMock.mockReset();vi.stubGlobal("fetch",fetchMock); fetchMock.mockResolvedValue({ ok:true,json:async()=>snapshot }); });
afterEach(() => {cleanup();vi.unstubAllGlobals();});
describe("管理员资源分配",()=>{
 it("保存智能体变更时保留已分配 Skill 和版本号",async()=>{
  const close=vi.fn();render(<App><ResourceManagement user={user} kind="agents" onClose={close}/></App>);
  await screen.findByText("待分配智能体");
  fireEvent.click(screen.getAllByRole("checkbox")[1]);
  fireEvent.click(screen.getByRole("button",{name:"保存分配"}));
  await waitFor(()=>expect(close).toHaveBeenCalledOnce());
  const request=fetchMock.mock.calls.find(([,options])=>options?.method==="PUT");
  expect(JSON.parse(request![1].body)).toEqual({agents:["agent-a","agent-b"],skills:["skill-a"],revision:3});
 });
 it("并发修改被拒绝时保留弹窗和错误原因",async()=>{
  const close=vi.fn();render(<App><ResourceManagement user={user} kind="skills" onClose={close}/></App>);
  await screen.findByText("应收合并");
  fetchMock.mockResolvedValueOnce({ok:false,json:async()=>({detail:"分配已被其他管理员修改，请刷新后重试"})});
  fireEvent.click(screen.getByRole("button",{name:"保存分配"}));
  await screen.findByText("分配已被其他管理员修改，请刷新后重试");
  expect(close).not.toHaveBeenCalled();
 });
 it("管理员直接进入统一维护，不显示分配表单",async()=>{
  fetchMock.mockResolvedValue({ok:true,json:async()=>({...snapshot,administrator:true})});
  render(<App><ResourceManagement user={{...user,role:"admin"}} kind="agents" onClose={()=>{}}/></App>);
  await screen.findByText("管理员智能体维护");
  expect(screen.queryByText("分配给此用户")).toBeNull();
  expect(screen.queryByRole("button",{name:"保存分配"})).toBeNull();
 });
});
