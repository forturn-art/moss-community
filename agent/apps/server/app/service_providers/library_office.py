"""Platform Office consumer of the declared library protocol; no private stores."""
import base64
import hashlib
from pathlib import Path
import uuid
from dsh_plugin_runtime.host import require_principal
from ._resource_library_bridge import _host, _result
from .library_files import HostedFileAccessService
from ..trusted_actions import trusted_call


class HostedOfficeFiles:
    def __init__(self,principal):
        self.principal=require_principal(principal)
        self.access=HostedFileAccessService()
        self.cancel_event=None
        self.deadline=None
        self.namespace='resource.library.office.v1'

    def _request(self,request):
        self.access._check(self.cancel_event,self.deadline)
        payload={'action':'office','request':request}
        if self.deadline is not None:payload['deadline']=self.deadline
        method=request['action']
        if method in ('describe','describe_file','versions','status'):
            return _result(_host().call('resource-library','query',payload,self.principal,cancel_event=self.cancel_event))
        return _result(trusted_call(_host(),'resource-library','office.'+method,payload,self.principal,cancel_event=self.cancel_event,deadline=self.deadline))

    def get(self,fid):
        try:info=self.access.invoke({'action':'describe','file_ref':fid},self.principal,cancel_event=self.cancel_event,deadline=self.deadline)
        except ValueError as exc:
            if str(exc)=='file_not_found':return None
            raise
        return {**info,'id':fid,'tenant':self.principal.tenant_id,'owner_account_id':self.principal.account_id,
            'content_hash':info['sha256'],'size_bytes':info['total_bytes'],'type':Path(info['name']).suffix[1:]}

    def lifecycle(self,fid):
        return _result(_host().call('resource-library','query',{'action':'file_status','file_ref':fid},self.principal))

    def file_versions(self,fid):
        return self.version_catalog(fid)['items']

    def version_catalog(self,fid):
        """Exact artifact identity plus a bounded version window, in one read."""
        value=self._request({'action':'describe_file','file_ref':fid})
        if not value.get('office_ref'):
            record=self.get(fid)
            return {'artifact_version':None,'items':[{'id':fid,'name':record['name'],
                'version':record['version'],'lifecycle':record['lifecycle']}]}
        result=self._request({'action':'versions','office_ref':value['office_ref'],'limit':51})
        return {'artifact_version':value['artifact_version'],'items':[{'id':r['file_ref'],
            'name':r['name'],'version':r['artifact_version'],'lifecycle':r['lifecycle']} for r in result['items']]}

    def metadata(self,fid):
        return self._request({'action':'describe_file','file_ref':fid})['metadata']

    def review(self,fid,review):
        value=self._request({'action':'describe_file','file_ref':fid})
        if not value.get('office_ref'):return
        info=value['file']
        incoming={k:v for k,v in review.items() if k in ('render_status','covered_pages','total_pages','issues','expected_pages','expected_pages_source')}
        request={'action':'review','office_ref':value['office_ref'],'expected_file_version':info['version'],
            'expected_sha256':info['sha256'],'expected_metadata_revision':value['metadata_revision'],
            'idempotency_key':'review-'+uuid.uuid4().hex,'review':incoming}
        return self._request(request)

    def list_all(self,tenant):
        if tenant!=self.principal.tenant_id:raise ValueError('file_not_found')
        return _result(_host().call('resource-library','query',{'action':'list_files'},self.principal))

    def save_file(self,fid):
        from ..api._library_file_bridge import upload_action
        state=self.lifecycle(fid)
        return upload_action({'action':'save','file_ref':fid,'expected_version':state['version'],
            'idempotency_key':'office-save-'+uuid.uuid4().hex},self.principal)

    def publish(self,name,content,*,conversation_id,metadata,parent_file_id=None,
                expected_parent_file_version=None,expected_parent_sha256=None):
        digest=hashlib.sha256(content).hexdigest()
        request={'action':'begin','name':name,'content_type':'application/octet-stream','size_bytes':len(content),
            'content_sha256':digest,'conversation_id':conversation_id,'metadata':metadata,
            'idempotency_key':'office-'+uuid.uuid4().hex}
        if parent_file_id:
            parent=self._request({'action':'describe_file','file_ref':parent_file_id})
            if not parent.get('office_ref'):raise ValueError('office_parent_not_found')
            if expected_parent_file_version is not None or expected_parent_sha256 is not None:
                if (parent['file']['version']!=expected_parent_file_version
                        or parent['file']['sha256']!=expected_parent_sha256):
                    raise ValueError('file_version_conflict_read_again')
            else:
                expected_parent_file_version=parent['file']['version']
                expected_parent_sha256=parent['file']['sha256']
            request.update(parent_office_ref=parent['office_ref'],parent_file_id=parent_file_id,
                expected_parent_file_version=expected_parent_file_version,
                expected_parent_sha256=expected_parent_sha256)
        begun=self._request(request)
        common={'office_ref':begun['office_ref'],'upload_ref':begun['upload_ref']}
        status=begun
        try:
            for offset in range(0,len(content),256*1024):
                status=self._request({'action':'append',**common,'offset':offset,
                    'content_base64':base64.b64encode(content[offset:offset+256*1024]).decode()})
            status=self._request({'action':'seal',**common,'expected_version':status['version']})
            result=self._request({'action':'publish',**common,'expected_version':status['version'],
                'idempotency_key':'office-publish-'+begun['office_ref']})
        except BaseException:
            # Cancel only an actually pending upload, with its current revision;
            # a lost publication response is recovered by status, never deleted.
            current=self._request({'action':'status',**common})
            if current.get('state') not in ('published','published_temporary'):
                self._request({'action':'cancel',**common,'expected_version':current['version'],
                    'idempotency_key':'office-cancel-'+begun['office_ref']})
                raise
            result=current
        # The public publication receipt already identifies the committed file.
        # A second read may be cancelled or revoked after commit; it must not
        # erase the publication fact or cause this write to be retried.
        if (result.get('state') not in ('published','published_temporary')
                or not isinstance(result.get('file_ref'),str) or not result['file_ref']
                or result.get('content_sha256')!=digest or result.get('size_bytes')!=len(content)
                or type(result.get('file_version')) is not int
                or not result.get('artifact_ref') or type(result.get('artifact_version')) is not int):
            raise ValueError('office_publication_receipt_invalid')
        return {'id':result['file_ref'],'file_ref':result['file_ref'],'name':name,
            'tenant':self.principal.tenant_id,'owner_account_id':self.principal.account_id,
            'sha256':digest,'content_hash':digest,'total_bytes':len(content),'size_bytes':len(content),
            'type':Path(name).suffix[1:],'version':result['file_version'],
            'lifecycle':result['lifecycle'],'expires_at':result.get('expires_at'),
            'artifact_id':result['artifact_ref'],'artifact_version':result['artifact_version'],
            'parent_id':result.get('parent_file_id')}
