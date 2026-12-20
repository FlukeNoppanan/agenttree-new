"""Independent acceptance probes; only isolated synthetic databases/providers."""
import json
from sqlalchemy import select
from agenttree.providers import ProviderResponse
from tests.test_public_api import clients
from tests.test_runs import runtime_tree,ScriptedProvider
from backend.services.runtime_builder import RuntimeBuilder
from backend.services.tree_service import TreeService
from backend.services.run_service import RunService
from backend.models.provider import ProviderModel
from backend.schemas.run import InvocationRequest


def test_missing_required_deliverable_does_not_become_completed(database):
 tree,_,_=runtime_tree(database)
 class Reviewer(ScriptedProvider):
  def generate(self,request):
   if request.metadata.get('strategy')=='final_review':return ProviderResponse(json.dumps({'decision':'revise','feedback':'Required deliverable is missing','metadata':{'deliverable_usable':False}}),self.name,model=self.config.model)
   return super().generate(request)
 builder=RuntimeBuilder(database,provider_factory=lambda connection,model,credential,name:Reviewer(name,model))
 result=RunService(database,builder).invoke(tree.id,InvocationRequest(input={'objective':'Inspect network logs'},execution_mode='deep'))
 assert result.final_status=='failed'
 assert result.output['success'] is False
 assert result.status.value=='failed',f'Unsuccessful Core result exposed as {result.status.value}, final_status={result.final_status}'


def test_catalog_does_not_advertise_unavailable_model_as_ready(clients):
 admin,_,factory=clients
 with factory() as db:
  tree,connection,_=runtime_tree(db);TreeService(db).validate(tree.id,mark_ready=True);tree_id=tree.id
  model=db.scalar(select(ProviderModel).where(ProviderModel.provider_connection_id==connection.id));model.is_available=False;db.commit()
  assert not RuntimeBuilder(db).validate(tree_id).valid
 catalog=admin.get('/api/workspace/catalog').json()
 listed=next(t for t in catalog['trees'] if t['id']==tree_id)
 assert listed['ready'] is False,'Catalog still advertises ready after the configured model becomes unavailable'
