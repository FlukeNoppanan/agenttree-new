import json
import pytest
from agenttree import Task
from agenttree.core import ProviderRootPlanner, ProviderFinalReviewer, StaticFinalReviewer
from agenttree.models import ReviewDecision
from agenttree.providers import MockProvider
from tests.test_root_runtime import make_tree

def test_chat_deep_direct_review_avoids_unrelated_managers():
    planner=ProviderRootPlanner(MockProvider(response_content='{"delegate":false,"direct_output":"Completed file task"}'))
    provider=MockProvider(response_content='{"decision":"pass","feedback":"checked"}')
    tree,_=make_tree(planner=planner,final_reviewer=ProviderFinalReviewer(provider))
    result=tree.run(Task('Create a short file',execution_mode='deep',metadata={'allow_deep_direct_review':True}))
    assert result.success and result.final_output=='Completed file task' and result.manager_results==()
    assert len(result.final_reviews)==1 and result.metadata['review_performed']
    assert len(provider.requests)==1
    evidence=provider.requests[0].context['manager_review_result']['metadata']
    assert evidence['direct_output']=='Completed file task' and evidence['direct_response']

@pytest.mark.parametrize('decision',[ReviewDecision.FAIL,ReviewDecision.REVISE])
def test_direct_work_missing_required_deliverable_fails(decision):
    planner=ProviderRootPlanner(MockProvider(response_content='{"delegate":false,"direct_output":"Unverified file"}'))
    class MissingDeliverable(StaticFinalReviewer):
        def review(self, *args):
            result = super().review(*args)
            result.metadata["deliverable_usable"] = False
            return result

    tree,_=make_tree(planner=planner,final_reviewer=MissingDeliverable(decision,feedback='Missing requested PDF'))
    result=tree.run(Task('Create PDF',execution_mode='deep',metadata={'allow_deep_direct_review':True}))
    assert not result.success and result.final_output is None
    assert result.error['type']=='NoUsableResult' and len(result.final_reviews)==1

def test_chat_deep_can_review_single_root_without_fake_hierarchy():
    tree,_=make_tree(planner=ProviderRootPlanner(MockProvider(response_content='{"delegate":false,"direct_output":"A clear answer"}')),managers=0,specialists=0)
    result=tree.run(Task('Explain simply',execution_mode='deep',metadata={'allow_deep_direct_review':True}))
    assert result.success and len(result.final_reviews)==1


def test_direct_revision_uses_review_feedback_and_rechecks_changed_answer():
    from agenttree.core.root import BaseRootPlanner, RootPlan

    class Planner(BaseRootPlanner):
        def plan(self, task, root):
            if correction := task.context.data.get("direct_revision"):
                assert correction["feedback"] == "Describe only the registered capabilities"
                return RootPlan(False, ", ".join(agent["name"] for agent in task.metadata["registered_team"]))
            return RootPlan(False, "Unverified capability")

    tree, _ = make_tree(planner=Planner(), final_reviewer=StaticFinalReviewer(outcomes=[
        (ReviewDecision.REVISE, "Describe only the registered capabilities"), (ReviewDecision.PASS, "Checked")]))
    task = Task("What can this team do?", execution_mode="deep",
                metadata={"allow_deep_direct_review": True, "allow_direct_correction": True})
    result = tree.run(task)
    assert result.success and "Manager 0" in result.final_output
    assert [r.decision for r in result.final_reviews] == [ReviewDecision.REVISE, ReviewDecision.PASS]
    assert [e.metadata["attempt"] for e in result.trace.events if e.event_type == "root.direct_correction"] == [1]
