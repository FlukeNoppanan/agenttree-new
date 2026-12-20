"""Acceptance expectations, including deliberate probes beyond current regression.
Failures are findings to investigate; these tests do not patch production code.
"""
import json,random,time
from dataclasses import replace
from threading import Event
import pytest
from agenttree import AgentTree,AgentTreeConfig,RootAgent,ManagerAgent,SpecialistAgent,Task
from agenttree.core import (BaseTaskDecomposer,BaseSpecialistExecutor,BaseManagerReviewer,RuleBasedTaskTriage,StaticManagerReviewer,StaticFinalReviewer,StaticTaskDecomposer,ProviderRootPlanner,ProviderRootSynthesizer,ExecutionRuntime)
from agenttree.models import AgentResult,Subtask,SubtaskTemplate,ReviewResult,ReviewDecision
from agenttree.providers import MockProvider,ProviderConfig,ProviderRequest,ProviderResponse,BaseProvider,ProviderCapabilities
from agenttree.core.routing import select_cover
from agenttree.core.dependencies import ordered_subtasks
from agenttree.providers.traffic import GovernedProvider,ProviderRequestGovernor
from agenttree.providers.exceptions import ProviderUnavailableError


def make(worker_caps=('work',),required=('work',),manager_caps=('manage',),triage_caps=('manage',)):
 class Executor(BaseSpecialistExecutor):
  def __init__(self):self.calls=[]
  def execute(self,task,subtask,specialist):self.calls.append(subtask.id);return AgentResult(specialist.id,True,'done')
 executor=Executor();tree=AgentTree(root_agent=RootAgent(name='Root'),triage=RuleBasedTaskTriage({},fallback_capabilities=triage_caps),decomposer=StaticTaskDecomposer((SubtaskTemplate('Work',required),)),executor=executor,manager_reviewer=StaticManagerReviewer(),final_reviewer=StaticFinalReviewer(),config=AgentTreeConfig(routing_policy='minimal'))
 manager=ManagerAgent(name='Manager',capabilities=manager_caps);tree.register_manager(manager);tree.register_specialist(manager,SpecialistAgent(name='Worker',capabilities=worker_caps));return tree,executor


def test_minimal_routing_preserves_registry_whitespace_normalization():
 tree,executor=make(worker_caps=(' Work ',),manager_caps=(' Manage ',))
 result=tree.run(Task('Work'))
 assert result.success,'Registered capabilities with surrounding whitespace must route consistently'
 assert len(executor.calls)==1


def test_explicit_root_instruction_reaches_direct_planning_provider():
 marker='Always append ROOT_POLICY_MARKER to the final answer.'
 provider=MockProvider(response_content='{"delegate":false,"direct_output":"Hello"}')
 ProviderRootPlanner(provider).plan(Task('Say hello'),RootAgent(name='Root',description=marker))
 request=provider.requests[0]
 assert marker in (request.system_prompt or '')+json.dumps(request.context),'Configured Root instructions are absent from the provider request'


def test_all_requested_capabilities_are_accounted_for_before_success():
 tree,executor=make(required=('work','unavailable'))
 result=tree.run(Task('Perform work and the unavailable capability'))
 assert not result.success,'Incomplete capability coverage was reported as success'


def test_stream_transient_failure_before_output_gets_bounded_retry():
 class Transient(BaseProvider):
  def __init__(self):super().__init__(ProviderConfig('transient'));self.count=0
  def generate(self,request):raise AssertionError('stream only')
  def generate_stream(self,request):
   from agenttree.providers import ProviderStreamChunk
   self.count+=1
   if self.count==1:raise ProviderUnavailableError('temporary unavailable')
   yield ProviderStreamChunk(response=ProviderResponse('ready',self.name))
 provider=Transient();governor=ProviderRequestGovernor(retries=1,max_wait=1)
 governor.cooldown=lambda *a,**kw:0
 wrapped=GovernedProvider(provider,governor=governor)
 assert list(wrapped.generate_stream(ProviderRequest('test')))[0].response.content=='ready'
 assert provider.count==2


@pytest.mark.parametrize('seed',range(30))
def test_random_dag_runs_only_after_accepted_parent(seed):
 rng=random.Random(seed);count=rng.randint(3,12);links={str(i):tuple(str(j) for j in range(i) if rng.random()<.3) for i in range(count)}
 # Force the dependency execution path while leaving independent branches.
 links['1']=('0',)
 class Jobs(BaseTaskDecomposer):
  def decompose(self,task,manager,triage):
   jobs=[Subtask(task.id,manager.id,'Task '+k,id=k,required_capabilities=('work',),depends_on=v) for k,v in links.items()];rng.shuffle(jobs);return tuple(jobs)
 accepted=set();calls=[]
 class Review(BaseManagerReviewer):
  def review(self,task,subtask,manager,executions):accepted.add(subtask.id);return ReviewResult(ReviewDecision.PASS,manager.id)
 class Execute(BaseSpecialistExecutor):
  def execute(self,task,subtask,specialist):
   assert set(subtask.depends_on)<=accepted
   actual={i['subtask_id']:i['outputs'] for i in subtask.metadata['dependency_outputs']}
   assert actual=={parent:['output-'+parent] for parent in subtask.depends_on}
   calls.append(subtask.id);return AgentResult(specialist.id,True,'output-'+subtask.id)
 tree=AgentTree(root_agent=RootAgent(name='Root'),triage=RuleBasedTaskTriage({},fallback_capabilities=('manage',)),decomposer=Jobs(),executor=Execute(),manager_reviewer=Review(),final_reviewer=StaticFinalReviewer(),config=AgentTreeConfig(routing_policy='minimal'))
 m=ManagerAgent(name='Manager',capabilities=('manage',));tree.register_manager(m)
 for i in range(5):tree.register_specialist(m,SpecialistAgent(name='Equivalent '+str(i),capabilities=('work',)))
 assert tree.run(Task('DAG acceptance')).success
 assert len(calls)==count and len(set(calls))==count


def test_failure_blocks_transitive_descendants_but_independent_branch_runs():
 class Jobs(BaseTaskDecomposer):
  def decompose(self,t,m,tr):return tuple(Subtask(t.id,m.id,k,id=k,required_capabilities=('work',),depends_on=v) for k,v in [('grandchild',('child',)),('parent',()),('independent',()),('child',('parent',))])
 class Review(BaseManagerReviewer):
  def review(self,t,s,m,e):return ReviewResult(ReviewDecision.FAIL if s.id=='parent' else ReviewDecision.PASS,m.id)
 tree,executor=make();tree._decomposer=Jobs();tree._manager_reviewer=Review()
 result=tree.run(Task('Failure propagation'))
 assert result.status.value=='completed' and executor.calls==['parent','independent']
 assert result.success is True  # Existing Core contract: partial is truthfully distinguished by status, not this boolean.
 assert len([e for e in result.trace.events if e.event_type=='subtask.dependency.blocked'])==2


def test_twenty_background_runs_keep_queue_events_and_results_isolated():
 runtime=ExecutionRuntime(max_workers=3,max_pending=20)
 try:
  handles=[runtime.submit(make()[0],Task('Isolated '+str(i))) for i in range(20)]
  for h in handles:
   r=h.result(timeout=20);assert r.success and r.task_id==h.execution_id
   events=h.events(limit=1000);assert all(e.execution_id==h.execution_id and e.event.task_id==h.execution_id for e in events)
   sequences=[e.sequence for e in events];assert sequences==list(range(1,len(sequences)+1))
   assert sum(e.event.event_type=='execution.completed' for e in events)==1
 finally:runtime.shutdown()


@pytest.mark.parametrize('mode',['fast','deep'])
@pytest.mark.parametrize('background',[False,True])
def test_successful_root_tool_artifact_is_in_final_result(mode,background):
 from agenttree.core.artifacts import create_artifact_tool
 class Provider(BaseProvider):
  def __init__(self):super().__init__(ProviderConfig('artifact-fixture'))
  @property
  def capabilities(self):return ProviderCapabilities(tool_calling=True)
  def generate(self,request):
   if not request.tool_history:
    return ProviderResponse('',self.name,tool_calls=({'id':'make-file','function':{'name':'create_artifact','arguments':json.dumps({'name':'acceptance.txt','type':'text','content':'acceptance','media_type':'text/plain'})}},))
   return ProviderResponse('{"delegate":false,"direct_output":"CREATED"}',self.name)
 provider=Provider();tree,_=make();tree.register_provider(provider);tree.bind_provider(tree.root_agent,provider)
 tool=create_artifact_tool();tree.register_tool(tool);tree.bind_tool(tree.root_agent,tool)
 task=Task('Create acceptance.txt',execution_mode=mode,metadata={'allow_deep_direct_review':True})
 runtime=ExecutionRuntime()
 try:
  result=runtime.submit(tree,task).result(timeout=10) if background else tree.run(task)
  assert result.success
  assert len(result.artifacts)==1,'Root Tool created bytes but FinalResult.artifacts omits the accepted file'
 finally:runtime.shutdown()


def test_structured_repair_keeps_successful_tool_history_and_does_not_repeat_effect():
 from agenttree.tools import FunctionTool
 effects=[];observed=[]
 class Provider(BaseProvider):
  def __init__(self):super().__init__(ProviderConfig('repair-fixture'))
  @property
  def capabilities(self):return ProviderCapabilities(tool_calling=True)
  def generate(self,request):
   repair='structured_decision_repair' in request.context
   observed.append((repair,len(request.tool_history)))
   if not request.tool_history:
    return ProviderResponse('',self.name,tool_calls=({'id':'write-repair' if repair else 'write-initial','function':{'name':'record_work','arguments':'{}'}},))
   return ProviderResponse('{"delegate":false,"direct_output":"DONE"}' if repair else 'DONE',self.name)
 provider=Provider();tree,_=make();tree.register_provider(provider);tree.bind_provider(tree.root_agent,provider)
 tool=FunctionTool(name='record_work',function=lambda:effects.append('effect') or 'stored');tree.register_tool(tool);tree.bind_tool(tree.root_agent,tool)
 result=tree.run(Task('Record work once'))
 assert result.success
 assert effects==['effect'],f'Structured repair repeated the committed effect: {effects}; history lengths={observed}'


@pytest.mark.parametrize("background", [False, True])
def test_repair_preserves_tool_round_budget(background):
    from agenttree.tools import FunctionTool
    from agenttree.providers.exceptions import ProviderConfigurationError
    effects = []
    class Provider(BaseProvider):
        def __init__(self):
            super().__init__(ProviderConfig("budget-fixture"))
        @property
        def capabilities(self):
            return ProviderCapabilities(tool_calling=True)
        def generate(self, request):
            if request.tool_history and "structured_decision_repair" not in request.context:
                return ProviderResponse("invalid JSON", self.name)
            return ProviderResponse("", self.name, tool_calls=({"id": "again", "function": {
                "name": "record_work", "arguments": "{}"}},))
    provider = Provider()
    tree, _ = make()
    tree._config = replace(tree._config, max_tool_rounds=1)
    tree.register_provider(provider)
    tree.bind_provider(tree.root_agent, provider)
    tool = FunctionTool(name="record_work", function=lambda: effects.append("effect") or "stored")
    tree.register_tool(tool)
    tree.bind_tool(tree.root_agent, tool)
    runtime = ExecutionRuntime()
    try:
        from agenttree.core.execution_runtime import ExecutionFailed
        with pytest.raises((ProviderConfigurationError, ExecutionFailed)):
            if background:
                runtime.submit(tree, Task("Only once")).result(timeout=10)
            else:
                tree.run(Task("Only once"))
        assert effects == ["effect"]
    finally:
        runtime.shutdown()


def test_stream_failure_after_output_is_not_replayed():
    from agenttree.providers import ProviderStreamChunk
    class Provider(BaseProvider):
        def __init__(self):
            super().__init__(ProviderConfig("stream-fixture"))
            self.calls = 0
        def generate(self, request):
            raise AssertionError("stream only")
        def generate_stream(self, request):
            self.calls += 1
            yield ProviderStreamChunk(response=ProviderResponse("partial", self.name))
            raise ProviderUnavailableError("interrupted")
    provider = Provider()
    wrapped = GovernedProvider(provider, governor=ProviderRequestGovernor(retries=2, max_wait=1))
    with pytest.raises(ProviderUnavailableError):
        list(wrapped.generate_stream(ProviderRequest("test")))
    assert provider.calls == 1


def test_legacy_all_routing_retains_any_matching_semantics():
    worker = SpecialistAgent(name="Worker", capabilities=("work",))
    assert select_cover((worker,), ("work", "unavailable"), "all") == (worker,)
    assert select_cover((worker,), ("work", "unavailable"), "minimal") == ()

@pytest.mark.parametrize('stage', ['root_planning', 'triage', 'decomposition', 'manager_review', 'final_review'])
def test_cerebras_control_decisions_use_closed_strict_schema(stage):
    from agenttree.providers import CerebrasProvider
    from agenttree.core.decision_contracts import decision_format
    provider = CerebrasProvider(ProviderConfig('cerebras', model='qwen-3.8-27b'), api_key='test-only')
    contract = decision_format(stage, {})
    _, payload = provider._chat_payload(ProviderRequest('test', response_format=contract))
    actual = payload['response_format']['json_schema']
    assert actual['strict'] is True
    assert actual['schema']['additionalProperties'] is False
    assert 'strict' not in contract['json_schema']
    assert provider.capabilities.structured_output is True


def test_cerebras_does_not_mix_tools_and_response_format():
    from agenttree.providers import CerebrasProvider
    from agenttree.core.decision_contracts import decision_format
    provider = CerebrasProvider(ProviderConfig('cerebras', model='qwen-3.8-27b'), api_key='test-only')
    _, payload = provider._chat_payload(ProviderRequest('test', response_format=decision_format('root_planning', {}),
        tools=({'name': 'work', 'description': 'test', 'parameters': {'type': 'object', 'properties': {}}},)))
    assert 'tools' in payload and 'response_format' not in payload


@pytest.mark.parametrize('strategy', ['manager_review', 'final_review'])
def test_review_rejects_artifact_write_but_keeps_lookup_tools(strategy):
 from agenttree.core.artifacts import create_artifact_tool
 from agenttree.tools import FunctionTool, ToolRegistry, ToolBindingRegistry
 from agenttree.tools.runtime import ToolSession
 agent=ManagerAgent(name='Reviewer') if strategy=='manager_review' else RootAgent(name='Reviewer')
 artifact=create_artifact_tool();lookup=FunctionTool(name='lookup',function=lambda:'evidence')
 registry=ToolRegistry();bindings=ToolBindingRegistry()
 for tool in (artifact,lookup):registry.register(tool);bindings.assign(agent.id,tool.id)
 class Provider(BaseProvider):
  def __init__(self):super().__init__(ProviderConfig('review-stage'));self.requests=[]
  @property
  def capabilities(self):return ProviderCapabilities(tool_calling=True)
  def generate(self,request):
   self.requests.append(request)
   if not request.tool_history:
    # Reject a provider's unsolicited write even though it was not advertised.
    return ProviderResponse('',self.name,tool_calls=(
     {'id':'unrequested-file','function':{'name':'create_artifact','arguments':'{"name":"extra.txt","type":"text","content":"extra"}'}},
     {'id':'lookup-evidence','function':{'name':'lookup','arguments':'{}'}}))
   return ProviderResponse('{"decision":"pass"}',self.name)
 provider=Provider();session=ToolSession(registry,bindings,(agent,),AgentTreeConfig(),'review-run')
 response=session.generate(agent.id,provider,ProviderRequest('Review existing files'),strategy)
 assert response.content=='{"decision":"pass"}'
 assert [item['name'] for item in provider.requests[0].tools]==['lookup']
 results=provider.requests[-1].tool_history[0]['results']
 assert results[0]['success'] is False and results[0]['error']=='ToolStageNotAllowed'
 assert results[1]['success'] is True and results[1]['output']=='evidence'
 assert session.metrics['executed']==1


@pytest.mark.parametrize('background',[False,True])
def test_deep_review_does_not_add_unrequested_deliverable(background):
 from agenttree.core import ProviderFinalReviewer
 from agenttree.core.artifacts import create_artifact_tool
 class Provider(BaseProvider):
  def __init__(self):super().__init__(ProviderConfig('single-file-review'));self.requests=[]
  @property
  def capabilities(self):return ProviderCapabilities(tool_calling=True,structured_output=True)
  def generate(self,request):
   self.requests.append(request)
   if request.metadata['strategy']=='final_review':
    assert not request.tools
    return ProviderResponse('{"decision":"pass","feedback":"Requested file verified"}',self.name)
   if not request.tool_history:
    return ProviderResponse('',self.name,tool_calls=({'id':'requested-file','function':{'name':'create_artifact','arguments':'{"name":"acceptance.txt","type":"text","content":"acceptance"}'}},))
   return ProviderResponse('{"delegate":false,"direct_output":"CREATED"}',self.name)
 provider=Provider();tree,_=make();tree._final_reviewer=ProviderFinalReviewer(provider)
 tree.register_provider(provider);tree.bind_provider(tree.root_agent,provider)
 tool=create_artifact_tool();tree.register_tool(tool);tree.bind_tool(tree.root_agent,tool)
 task=Task('Create exactly one acceptance.txt',execution_mode='deep',metadata={'allow_deep_direct_review':True})
 runtime=ExecutionRuntime()
 try:
  result=runtime.submit(tree,task).result(timeout=10) if background else tree.run(task)
  assert result.success and result.final_output=='CREATED'
  assert [a.name for a in result.artifacts]==['acceptance.txt']
  assert len(result.final_reviews)==1
  assert len(provider.requests)==3
 finally:runtime.shutdown()
