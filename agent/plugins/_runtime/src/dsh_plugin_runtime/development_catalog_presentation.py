"""Field-only presentation from selected workspace declarations; never rewrites v1."""
import json
import re
from pathlib import PurePosixPath
from dsh_plugin_sdk.localization import MessageDescriptor, SUPPORTED_LOCALES
from .development_catalog import ProjectionError, load_catalog_json, read_catalog_source
from .localization_resources import parse_localization, validate_localization_values, LocalizationResourceError

FIELDS = ('name', 'summary', 'details.provider', 'details.input', 'details.output',
          'details.permissions', 'details.example', 'details.failure', 'details.limit')
_PLACEHOLDER = re.compile(r'{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}', re.ASCII)


def validate_record_ids(value):
    if (type(value) is not list or not 1 <= len(value) <= 64
            or any(type(v) is not str or len(v)>256 or not re.fullmatch(r'[a-z0-9][a-z0-9:._-]*', v) for v in value)
            or len(set(value)) != len(value)):
        raise ProjectionError('invalid_presentation_record_ids')
    return value


def _format(template, descriptor):
    # The existing public validators have already checked template and parameters.
    def scalar(value):
        if type(value) is float and value.is_integer(): return str(int(value))
        return str(value)
    return _PLACEHOLDER.sub(lambda m: scalar(descriptor.params[m[1]]), template)


def build_field_presentation(root, snapshot, record_ids, *, schema_version=1, births=None, compound=False):
    validate_record_ids(record_ids)
    records={r['id']:r for r in snapshot['records']}
    fields, gaps, manifests, resources, dependencies = [], [], {}, {}, {}
    if births:
        from .public_source_presentation import build_public_fields
        public_fields, public_gaps, public_dependencies = build_public_fields(root, records, record_ids, births, schema_version)
        fields.extend(public_fields);gaps.extend(public_gaps);dependencies.update(public_dependencies)
        if compound:
            from .public_source_compound import build_compound_fields
            extra, missing, proof = build_compound_fields(root, records, record_ids, births)
            fields.extend(extra);gaps.extend(missing);dependencies.update(proof)
    public_keys = {(row['record_id'], row['field_path']) for row in fields}
    invalid_sources = set()
    for record_id in record_ids:
        record=records.get(record_id)
        if record is None:
            gaps.append({'record_id':record_id,'reason':'record_not_found'});continue
        source=record['source'];reference=source['reference']
        manifest=None;declaration=None;bundles={};checked={}
        if re.fullmatch(r'plugins/[a-z0-9][a-z0-9_-]*/plugin.json',reference):
            if reference not in manifests:
                origin,metadata=load_catalog_json(root,reference)
                if origin.sha256 != source['sha256']:raise ProjectionError('source_changed')
                dependencies[reference]=origin.sha256
                try:
                    dec=parse_localization(metadata)
                    values={};parsed={};proofs={}
                    if dec:
                        for locale,name in dec.files:
                            relative=dec.package_path(metadata,name).as_posix()
                            ref=(PurePosixPath(reference).parent/relative).as_posix()
                            if ref not in resources:
                                stamp,raw=read_catalog_source(root,ref)
                                resources[ref]=(stamp,raw)
                            stamp,raw=resources[ref];values[relative]=raw;proofs[ref]=stamp.sha256
                        checked_values=validate_localization_values(metadata,values)
                        for locale,name in dec.files:
                            relative=dec.package_path(metadata,name).as_posix()
                            # JSON was duplicate-key checked by the original bundle validator.
                            parsed[locale]=json.loads(values[relative])['messages']
                        dependencies.update(proofs)
                    else:checked_values={}
                    manifests[reference]=(metadata,dec,parsed,checked_values)
                except (ValueError,TypeError,UnicodeError,KeyError,LocalizationResourceError):
                    manifests[reference]=(metadata,None,{}, {})
                    invalid_sources.add(reference)
            manifest,declaration,bundles,checked=manifests[reference]
            if dependencies[reference]!=source['sha256']:raise ProjectionError('source_changed')
        for field in FIELDS:
            if (record_id, field) in public_keys:continue
            raw=record.get(field) if '.' not in field else record.get('details',{}).get(field.split('.')[1])
            if raw is None:continue
            reason='invalid_source_declaration_or_resources' if reference in invalid_sources else 'missing_source_descriptor';location=None;descriptor=None
            if type(raw) is not str:
                gaps.append({'record_id':record_id,'field_path':field,'reason':'non_scalar_field'});continue
            if manifest and declaration:
                target={'name':'label','summary':'description','details.provider':'label'}.get(field)
                if target and raw==manifest.get(target) and (target!='label' or raw==manifest.get('name')):
                    try:
                        descriptor=MessageDescriptor.from_dict(manifest.get(target+'_descriptor'))
                        if descriptor.namespace!=declaration.namespace or _format(descriptor.fallback,descriptor)!=raw:
                            raise ValueError('fallback_mismatch')
                        location=target+'_descriptor'
                    except (ValueError,TypeError,KeyError):descriptor=None
            if descriptor is None:
                gaps.append({'record_id':record_id,'field_path':field,'reason':reason});continue
            values={}
            for locale in SUPPORTED_LOCALES:
                template=bundles.get(locale,{}).get(descriptor.key)
                if type(template) is str:
                    try:values[locale]=_format(template,descriptor)
                    except KeyError:pass
            # A different base source cannot license replacing the original raw field.
            if values.get('zh-Hans')!=raw:
                gaps.append({'record_id':record_id,'field_path':field,'reason':'base_resource_mismatch'});continue
            missing=[locale for locale in SUPPORTED_LOCALES if locale not in values]
            if missing:gaps.append({'record_id':record_id,'field_path':field,'reason':'missing_translation','locales':missing})
            proofs=[{'reference':ref,'sha256':digest} for ref,digest in sorted(dependencies.items())
                    if ref==reference or ref.startswith(str(PurePosixPath(reference).parent)+'/')]
            fields.append({'record_id':record_id,'field_path':field,'source':dict(source),'raw':raw,
                           'declaration':{'reference':reference,'field_path':location,'descriptor':descriptor.to_dict()},
                           'dependencies':proofs,'values':values})
        if any(type(v) in (dict,list) for v in record.get('details',{}).values()):
            gaps.append({'record_id':record_id,'reason':'compound_fields_require_source_declarations'})
    if len(fields)>512:raise ProjectionError('presentation_too_large')
    for reference,digest in dependencies.items():
        current,_=read_catalog_source(root,reference)
        if current.sha256!=digest:raise ProjectionError('source_changed')
    return {'schema_version':schema_version,'fields':fields,'gaps':gaps}
