"""Necessary routing, reviewed dependencies and compact review input."""
import json
from dataclasses import replace
import pytest
from agenttree import AgentTree, AgentTreeConfig, RootAgent, ManagerAgent, SpecialistAgent, Task
from agenttree.core import BaseSpecialistExecutor, BaseTaskDecomposer, BaseManagerReviewer, RuleBasedTaskTriage, StaticManagerReviewer, StaticFinalReviewer, ProviderFinalReviewer, ProviderTaskDecomposer
from agenttree.models import AgentResult, Subtask, ReviewResult, ReviewDecision
from agenttree.providers import MockProvider
from agenttree.providers.exceptions import normalize_provider_error
from agenttree.core.dependencies import ordered_subtasks
from agenttree.core.routing import select_cover
from agenttree.core.execution_codec import dumps,loads
class Jobs(BaseTaskDecomposer):
    def __init__(self, depends=True): self.depends=depends
    def decompose(self,task,manager,triage):
        return (Subtask(task.id,manager.id,'Produce evidence',id='parent',required_capabilities=('work',)),Subtask(task.id,manager.id,'Summarize evidence',id='child',required_capabilities=('work',),depends_on=('parent',) if self.depends else ()))
class Executor(BaseSpecialistExecutor):
    def __init__(self): self.calls=[]
    def execute(self,task,subtask,specialist):
        self.calls.append((subtask.id,subtask.metadata,task.metadata))
        return AgentResult(specialist.id,True,'revised evidence' if subtask.metadata.get('revision') else 'initial evidence')
class Reviewer(BaseManagerReviewer):
    def __init__(self,fail=False): self.calls=[];self.fail=fail
    def review(self,task,subtask,manager,executions):
        self.calls.append(subtask.id)
        decision=ReviewDecision.FAIL if self.fail and subtask.id=='parent' else ReviewDecision.REVISE if self.calls.count('parent')==1 and subtask.id=='parent' else ReviewDecision.PASS
        return ReviewResult(decision,manager.id,'Check evidence')
def tree(*,reviewer=None,final=None,depends=True,policy='minimal',backend=None):
    executor=Executor()
    runtime=AgentTree(root_agent=RootAgent(name='Root'),triage=RuleBasedTaskTriage({},fallback_capabilities=('manage',)),decomposer=Jobs(depends),manager_reviewer=reviewer or StaticManagerReviewer(),final_reviewer=final or StaticFinalReviewer(),executor=executor,config=AgentTreeConfig(routing_policy=policy),orchestration_backend=backend)
    manager=ManagerAgent(name='Manager',capabilities=('manage',));runtime.register_manager(manager)
    for name in ['Writer','Duplicate writer','Other writer']:runtime.register_specialist(manager,SpecialistAgent(name=name,capabilities=('work',)))
    return runtime,executor

def test_minimal_cover_uses_one_complete_agent_and_keeps_other_capabilities():
    a=SpecialistAgent(name='A',capabilities=('a',));b=SpecialistAgent(name='B',capabilities=('b',));both=SpecialistAgent(name='Both',capabilities=('a','b'))
    assert select_cover([a,b,both],['a','b'],'minimal')==(both,)
    assert select_cover([a,b],['a','b'],'minimal')==(a,b)
def test_sdk_avoids_duplicate_specialists_but_explicit_all_remains_available():
    minimal,executor=tree(depends=False);assert minimal.run(Task(objective='Work')).success;assert len(executor.calls)==2
    legacy,executor=tree(depends=False,policy='all');assert legacy.run(Task(objective='Work')).success;assert len(executor.calls)==6

def test_dependent_job_waits_for_reviewed_revision_and_checkpoint_round_trips():
    reviewer=Reviewer();runtime,executor=tree(reviewer=reviewer);result=runtime.run(Task(objective='Work'))
    assert result.success
    assert [item[0] for item in executor.calls]==['parent','parent','child']
    assert executor.calls[-1][1]['dependency_outputs']==[{'subtask_id':'parent','outputs':['revised evidence']}]
    assert loads(dumps(runtime.last_state)).execution_result.metadata['dependency_reviews'][0].revision_count==1
    assert reviewer.calls==['parent','parent','child']
def test_failed_dependency_does_not_call_downstream():
    runtime,executor=tree(reviewer=Reviewer(fail=True));result=runtime.run(Task(objective='Work'))
    assert not result.success
    assert [item[0] for item in executor.calls]==['parent']
    assert any(event.event_type=='subtask.dependency.blocked' for event in result.trace.events)
def test_root_revision_recomputes_predecessors_before_descendants():
    class Targeted(StaticFinalReviewer):
        def review(self, *args):
            review = super().review(*args)
            review.metadata["target_subtask_ids"] = ["parent"]
            return review

    runtime,executor=tree(final=Targeted(outcomes=((ReviewDecision.REVISE,'Reconsider evidence'),(ReviewDecision.PASS,'Accepted'))));result=runtime.run(Task(objective='Work'))
    assert result.success
    assert [item[0] for item in executor.calls]==['parent','child','parent','child']
    assert executor.calls[-1][2]['final_revision']['revision_number']==1
    assert executor.calls[-1][1]['dependency_outputs'][0]['outputs']==['revised evidence']
@pytest.mark.parametrize('dependencies',[('missing',),('parent',)])
def test_invalid_dependency_graph_fails_before_executor(dependencies):
    runtime,executor=tree();original=runtime._decomposer.decompose
    runtime._decomposer.decompose=lambda task,manager,triage:(replace(original(task,manager,triage)[0],depends_on=dependencies),original(task,manager,triage)[1])
    with pytest.raises(ValueError):runtime.run(Task(objective='Work'))
    assert executor.calls==[]
def test_dependency_cycle_rejected():
    with pytest.raises(ValueError,match='cycle'):ordered_subtasks((Subtask('task','m','A',id='a',depends_on=('b',)),Subtask('task','m','B',id='b',depends_on=('a',))))
def test_provider_decomposition_has_stable_dependency_ids_and_owned_target():
    task=Task(objective='Work');manager=ManagerAgent(name="Manager")
    from agenttree.models import TriageResult
    provider=MockProvider(response_content=json.dumps({'subtasks':[{'objective':'Create','required_capabilities':['work'],'specialist_id':'s'},{'objective':'Summarize','required_capabilities':['work'],'depends_on':[0]}]}))
    jobs=ProviderTaskDecomposer(provider=provider).decompose_with_candidates(task,manager,TriageResult(task.id,'Work',('work',)),('work',),[{'id':'s','name':'Writer','description':'Writes','capabilities':('work',)}])
    assert jobs[1].depends_on==(jobs[0].id,)
    assert jobs[0].metadata['preferred_specialist_id']=='s'
def test_root_review_uses_latest_outputs_and_omits_provider_diagnostics():
    runtime,_=tree(reviewer=Reviewer());result=runtime.run(Task(objective='Work'));provider=MockProvider(response_content='{"decision":"pass","feedback":"Accepted"}')
    ProviderFinalReviewer(provider=provider).review(Task(id=result.task_id,objective='Work'),runtime.root_agent,runtime.last_state.manager_review_result)
    context=json.dumps(provider.requests[0].context)
    parent=provider.requests[0].context['manager_review_result']['manager_results'][0]['subtask_outcomes'][0]
    assert len(parent['executions'])==1 and parent['executions'][0]['agent_result']['output']=='revised evidence'
    assert 'provider_metadata' not in context and 'revisions' not in context
def test_invalid_request_preserves_only_known_reason_without_provider_text():
    class Error(Exception):
        status_code=400;body={'error':{'code':'context_length_exceeded','message':'PRIVATE-PROMPT-AND-KEY'}}
    error=normalize_provider_error(Error())
    assert error.failure.reason_code=='context_length_exceeded'
    assert 'PRIVATE' not in str(error) and 'PRIVATE' not in str(error.failure.diagnostic())

def test_cross_manager_dependency_runs_producer_before_consumer():
    class SplitJobs(BaseTaskDecomposer):
        def decompose(self,task,manager,triage):
            return (Subtask(task.id,manager.id,manager.name,id='parent' if manager.name=='Source' else 'child',required_capabilities=('work',),depends_on=() if manager.name=='Source' else ('parent',)),)
    executor=Executor()
    runtime=AgentTree(root_agent=RootAgent(name='Root'),triage=RuleBasedTaskTriage({},fallback_capabilities=('source','consumer')),decomposer=SplitJobs(),manager_reviewer=StaticManagerReviewer(),final_reviewer=StaticFinalReviewer(),executor=executor,config=AgentTreeConfig(routing_policy='minimal'))
    for name,cap in [('Consumer','consumer'),('Source','source')]:
        manager=ManagerAgent(name=name,capabilities=(cap,));runtime.register_manager(manager);runtime.register_specialist(manager,SpecialistAgent(name=name+' worker',capabilities=('work',)))
    assert runtime.run(Task(objective='Create then summarize')).success
    assert [item[0] for item in executor.calls]==['parent','child']
    assert executor.calls[-1][1]['dependency_outputs'][0]['outputs']==['initial evidence']

def test_langgraph_obeys_the_same_reviewed_dependency_order():
    from agenttree.orchestration.backends import LangGraphOrchestrationBackend
    runtime,executor=tree(reviewer=Reviewer(),backend=LangGraphOrchestrationBackend())
    assert runtime.run(Task(objective='Work')).success
    assert [item[0] for item in executor.calls]==['parent','parent','child']

def test_provider_catalog_selects_the_semantically_requested_manager():
    from agenttree.core import ProviderTaskTriage
    from agenttree.orchestration import OrchestrationEngine
    from agenttree.registry import CapabilityRegistry
    registry=CapabilityRegistry()
    first=ManagerAgent(name='Writer',capabilities=('work',));second=ManagerAgent(name='Planner',capabilities=('work',))
    registry.register(first);registry.register(second)
    provider=MockProvider(response_content=json.dumps({'objective':'Plan','required_capabilities':['work'],'preferred_manager_ids':[second.id]}))
    plan=OrchestrationEngine(triage=ProviderTaskTriage(provider=provider),registry=registry,routing_policy='minimal').orchestrate(Task(objective='Make a plan'))
    assert plan.selected_manager_ids==(second.id,)
    assert len(provider.requests[0].context['available_managers'])==2
