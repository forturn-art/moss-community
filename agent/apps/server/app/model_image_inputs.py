"""Current, actor-authorized image snapshots for the existing native prompt path."""
import base64
import hashlib
import time
from pathlib import Path
from PIL import Image
from .attachments import OwnedAttachmentReader
from .model_catalog import resolve_model, deployment_items
from .model_catalog_store import ModelCatalogStore

# Stay below the public native process frame limit after base64 expansion.
_MAX_BYTES=2*1024*1024
_MEDIA={'PNG':'image/png','JPEG':'image/jpeg','WEBP':'image/webp'}
_SUFFIXES={'.png','.jpg','.jpeg','.webp'}

def requires_model_images(message, references):
    from .attachments import _MENTION
    return any(Path(name).suffix.lower() in _SUFFIXES
               for name in [*_MENTION.findall(message), *(ref['name'] for ref in references)])


def selection_allows_images(selection):
    limits = selection.get('execution_limits') or {}
    capabilities = selection.get('model_capabilities') or {}
    return (limits.get('allow_images') is True and
            'image' in (capabilities.get('input_modalities') or []))


def model_images_enabled(credential, account, *, requested_model=None, purpose=None, deadline=None, cancel_event=None):
    """Same tenant resolver as dispatch; no client image flag or supplier call."""
    from .hosting import get_host
    from dsh_plugin_runtime.adapters import principal_from_account
    rules=get_host().services['model_selection_rules']
    principal=principal_from_account(account)
    directory=ModelCatalogStore(credential.db_path,seed=deployment_items,decrypt=credential._decrypt, rules=rules, principal=principal)
    # Metadata-only discovery is required after native-source takeover and for
    # retained alias references. Keep the caller's absolute deadline and cancel.
    deadline=time.monotonic()+5 if deadline is None else deadline
    def native_source(item,revision):
        from .runtime import get_host_model_service
        from .model_catalog_store import ModelCatalogError
        host=get_host_model_service()
        if host is None:raise ModelCatalogError('model_source_unavailable')
        return host.native_source_for(item,revision,deadline=deadline,cancel_event=cancel_event)
    selected=resolve_model(directory,account['tenant_id'],requested_model=requested_model,purpose=purpose,
                           consumer='main-conversation',native_source_resolver=native_source)
    return (selected.get('execution_limits') or {}).get('allow_images') is True


def owned_image_blocks(app, account, refs, *, requested_model, purpose, deadline, cancel_event=None,
                       file_access=None, prepared_selection=None):
    if not refs:return []
    if not isinstance(refs,list) or len(refs)>1000 or any(not isinstance(ref,dict) or not {'file_id','name','version','sha256'}<=set(ref) for ref in refs):
        raise ValueError('invalid_image_references')
    if prepared_selection is None:
        allowed = model_images_enabled(app.credential_store,account,requested_model=requested_model,
                                       purpose=purpose,deadline=deadline,cancel_event=cancel_event)
    else:
        allowed = selection_allows_images(prepared_selection)
    if not allowed:
        return []
    reader=OwnedAttachmentReader(app.principal_from(account),file_access=file_access,cancel_event=cancel_event,deadline=deadline)
    blocks=[];used=0;seen=set()
    for ref in refs:
        fid=ref['file_id']
        if fid in seen:continue
        seen.add(fid)
        current=reader.get(fid)
        if current is None:raise ValueError('file_not_found')
        if any(current[key]!=ref[key] for key in ('name','version','sha256')):raise ValueError('file_changed')
        if Path(current['name']).suffix.lower() not in _SUFFIXES:continue
        if len(blocks)>=5:raise ValueError('model_image_count_exceeded')
        if current['total_bytes']>_MAX_BYTES-used:raise ValueError('model_image_too_large')
        with reader.service.snapshot(fid,reader.principal,cancel_event=cancel_event,deadline=deadline) as snapshot:
            if any(snapshot[key]!=ref[key] for key in ('name','version','sha256')):raise ValueError('file_changed')
            raw=snapshot['path'].read_bytes()
            if len(raw)!=current['total_bytes'] or hashlib.sha256(raw).hexdigest()!=ref['sha256']:raise ValueError('file_changed')
            try:
                import io
                with Image.open(io.BytesIO(raw)) as image:
                    media=_MEDIA.get(image.format)
                    if media is None or image.width*image.height>32_000_000:raise ValueError()
                    image.verify()
            except Exception:raise ValueError('model_image_invalid') from None
            used+=len(raw)
            blocks.append({'type':'image_url','image_url':{'url':'data:'+media+';base64,'+base64.b64encode(raw).decode('ascii')}})
    reader.verify_all()
    return blocks
