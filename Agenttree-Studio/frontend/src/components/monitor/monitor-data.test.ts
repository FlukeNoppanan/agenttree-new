import { describe, expect, it } from "vitest"
import { evidenceProjection, groupRuns, sampleState, workload, type RunEvidence } from "./monitor-data"
import type { LiveEvent, OperationalSnapshot, Run } from "@/lib/api"

const observed = "2026-11-26T00:00:00Z"
const snapshot = (runtime: Record<string,number>) => ({monitor:{observed_at:observed,runtime}}) as OperationalSnapshot
const idle = {runs_active:0,runs_pending:0,architect_active:0,architect_queued:0,qualification_active:0}
const event = (sequence:number,type:string,metadata:Record<string,unknown>, agent_id="agent") =>
  ({sequence,type,agent_id,agent_name:"Agent",payload:{metadata},created_at:observed}) as LiveEvent
const version = {id:"pinned",agents:[{id:"agent"}]} as RunEvidence["version"]
const run = {status:"running",tree_version_id:"pinned"} as NonNullable<RunEvidence["run"]>

describe("monitor evidence", () => {
  it.each(Object.keys(idle))("treats %s as work without changing health", key => {
    expect(workload(snapshot({...idle,[key]:2}))).toBe("busy")
  })
  it("distinguishes idle, missing and stale telemetry", () => {
    expect(workload(snapshot(idle))).toBe("idle")
    expect(workload(snapshot({runs_active:0}))).toBe("unknown")
    expect(workload()).toBe("unknown")
    expect(sampleState(snapshot(idle),false,Date.parse(observed)+60000).stale).toBe(true)
    expect(sampleState(snapshot(idle),true,Date.parse(observed)).stale).toBe(true)
  })
  it("groups multiple pending and active runs for the same team without collapsing other teams", () => {
    const row = (id:string,tree_id:string,status:Run["status"]) => ({id,tree_id,status} as Run)
    const rows = [row("one","A","running"),row("two","A","pending"),row("three","B","running"),row("one","A","running")]
    expect(Array.from(groupRuns(rows).values()).map(items => items.length)).toEqual([2,1])
  })
  it("projects observed operations only on the pinned graph and reconciles waits", () => {
    const start = event(1,"operation.in_flight",{operation_key:"op",operation_type:"manager.review"})
    const unknown = event(2,"operation.in_flight",{operation_key:"op2"},"new-version-agent")
    const wait = event(3,"provider.wait.started",{traffic_request_id:"request",reason:"cooldown"})
    const resume = event(4,"provider.wait.resumed",{traffic_request_id:"request"})
    const failed = event(5,"operation.failed",{operation_key:"op"})
    const projection = evidenceProjection({version,run,events:[start,unknown,wait]})
    expect(projection.states).toEqual({agent:"running"})
    expect(projection.waiting.has("agent")).toBe(true)
    expect(evidenceProjection({version,run,events:[start,wait,resume,failed]}).states).toEqual({agent:"failed"})
    expect(evidenceProjection({version,run,events:[start,wait,resume]}).waiting.size).toBe(0)
    expect(evidenceProjection({version,run,events:[start],incomplete:true}).states).toEqual({})
    expect(evidenceProjection({version,run:{...run,status:"completed"},events:[start,wait]}).waiting.size).toBe(0)
  })
})
