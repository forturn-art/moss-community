# Presentation only: exact identities observed in the official module inventory
# and trusted product service / manifest declarations. Never used for admission.
_NATIVE = {
    'assembly': '''
        dsh-plugin-manager/tools dsh-plugin-manager dsh-hmr dsh-typert-registry
        dsh-typert-loader dsh-api-gateway dsh-plugin-package-inventory-deepseek
        dsh-config-editor dsh-otel dsh-session-telemetry-otel dsh-sdk-app dsh-sdk-jsonrpc-server
    ''',
    'models': '''
        dsh-llm dsh-deepseek-llm-api-extensions dsh-agent dsh-agent-default-model
        dsh-llm-retry dsh-llm-pi-ai dsh-system-prompt dsh-agent-loop
        dsh-llm-deepseek-api-key dsh-llm-deepseek-account
    ''',
    'session_data': '''
        dsh-session dsh-session-log-deepseek dsh-session-title dsh-session-title-first-prompt-llm
        dsh-session-persistence-jsonl dsh-attachment-local dsh-session-query-sqlite
        dsh-session-projection dsh-storage dsh-storage-json dsh-storage-domain
        dsh-session-projection-cache dsh-token-meter dsh-compaction-basic dsh-command-compact
        dsh-spill-local dsh-spill-policy dsh-session-checkpoint-policy
        dsh-compaction-tool-result-pruner dsh-compaction-image-offload
    ''',
    'tools': '''
        dsh-working-directory dsh-tool-working-directory dsh-subprocess-local
        dsh-shell-env dsh-tool-bash dsh-tool-pwsh dsh-fs-observation-policy dsh-tool-fs
        dsh-tool-fs-search dsh-agent-instructions dsh-skill dsh-skill-filesystem
        dsh-tool-skill dsh-tool-call-timeout-policy dsh-repeat-tool-reminder
        dsh-web dsh-web-search-deepseek dsh-web-fetch-http dsh-tool-web dsh-mcp-resources
        dsh-tools dsh-tool-workspace-dependencies dsh-skill-office
    ''',
    'security': '''
        dsh-authorization dsh-deepseek-account-platform dsh-credentials-local dsh-sandbox-local
        dsh-sandbox-policy dsh-bash-sandbox dsh-pwsh-sandbox dsh-user-approval
        dsh-permission-presets dsh-fs-sandbox
    ''',
    'coordination': '''
        cordis-plugin-timer dsh-jobs-local dsh-tool-jobs dsh-goal dsh-goal-round-driver
        dsh-command-goal dsh-plan-mode dsh-subagent dsh-subagent-spawn-in-process
        dsh-subagent-fork-in-process dsh-tool-subagent-control dsh-tool-subagent-control/list-agents
        dsh-tool-subagent dsh-ptc-runtime-node dsh-workflow-ptc dsh-tool-workflow
        dsh-tool-todo dsh-tool-goal
    ''',
    'entry_points': 'dsh-user-questions dsh-settings dsh-commands dsh-command-feedback',
}
_NATIVE_ROLES = {
    '@deepseek-ai/' + module: role for role, modules in _NATIVE.items() for module in modules.split()
}
_PRODUCT = {
    'assembly': 'backup platform-development platform-development-sources platform-testing version-records backend-dev-bot',
    'models': 'task-dialogue model-management ds-bot platform-embeddings platform-model-runtime platform-model-policy platform-execution',
    'session_data': 'memory data-workspace database resource-library platform-conversation-evidence platform-database platform-library-assets platform-library-datasets platform-outputs platform-record platform-storage platform-storage-policy platform-database-policy platform-resource-context platform-resource-context-service',
    'tools': 'ocr file web-search asr tool_display sidebar-preview sidebar-files sidebar-browser platform-browser platform-browser-html platform-files-preprocess platform-file-sources',
    'security': 'platform-audit platform-config-supply platform-plugin-configuration platform-directory-service platform-file-sharing platform-directory security-audit',
    'coordination': 'platform-background-backup platform-tasks platform-task-policy user-message sms email',
    'entry_points': 'menu-management workbench personal-settings platform-navigation platform-legacy-feedback',
}
_PRODUCT_ROLES = {module: role for role, modules in _PRODUCT.items() for module in modules.split()}
_PROGRAM_ROLES = {'include:product-entry': 'models', 'include:product-governance': 'assembly'}
_PROVIDER_TEXT = {
    'platform-audit': ('审计记录服务', '记录平台操作，供获权人员追查。'),
    'platform-background-backup': ('后台任务与备份服务', '为后台任务执行及受管数据备份提供平台能力。'),
    'platform-browser-html': ('网页读取服务', '提供受控的 HTML 读取能力。'),
    'platform-config-supply': ('配置供给服务', '按调用方身份提供其有权读取的配置。'),
    'platform-plugin-configuration': ('插件配置服务', '提供插件配置的受管读取与维护接口。'),
    'platform-conversation-evidence': ('会话证据服务', '为会话相关操作提供可追溯证据。'),
    'platform-database': ('平台数据库服务', '为已授权的连接提供受管数据库访问。'),
    'platform-development': ('开发支撑服务', '提供平台受管的开发支撑接口。'),
    'platform-development-sources': ('开发来源服务', '为治理提供插件的开发来源记录。'),
    'platform-directory-service': ('身份目录服务', '提供平台受管的身份目录查询。'),
    'platform-embeddings': ('向量嵌入服务', '把获权提交的内容转换为可用于检索的向量。'),
    'platform-execution': ('对话执行服务', '提供受管的对话执行入口。'),
    'platform-files-preprocess': ('文件预处理服务', '为后续读取、识别和解析准备文件。'),
    'platform-file-sharing': ('文件分享服务', '按平台授权生成和解析文件分享。'),
    'platform-library-assets': ('空间资产服务', '提供个人空间内获权资产的读取与管理。'),
    'platform-library-datasets': ('空间数据集服务', '提供个人空间数据集的受管操作。'),
    'platform-outputs': ('成果输出服务', '提供平台成果的受管登记与读取接口。'),
    'platform-record': ('平台记录服务', '提供平台记录的受管访问。'),
    'platform-resource-context-service': ('资源上下文服务', '为当前调用提供获权的资源上下文。'),
    'platform-file-sources': ('文件来源服务', '按权限读取已登记来源中的文件。'),
    'platform-storage': ('存储管理服务', '提供平台的受管存储能力和容量管理。'),
    'platform-tasks': ('任务运行服务', '提供平台任务的受管运行接口。'),
    'platform-testing': ('测试支撑服务', '为平台测试流程提供受管接口。'),
    'platform-model-runtime': ('模型运行服务', '提供统一的受管模型调用入口。'),
    'platform-database-policy': ('数据库访问规则', '为受管数据库访问提供有限的规则判断。'),
    'platform-storage-policy': ('存储管理规则', '为受管存储操作提供有限的规则判断。'),
    'platform-legacy-feedback': ('旧反馈入口适配', '承接已经登记的旧反馈入口。'),
}

def role_for(node, *, native, layer):
    if node['node_type'] != 'plugin':
        return None
    if native:
        return _NATIVE_ROLES.get(node['module_name'])
    if node['module_name'] == 'local-extension' and not node.get('registration_id'):
        if node.get('read_only_reason') == 'official_profile_read_only':
            return _PROGRAM_ROLES.get(node['entry_id'])
        return None
    return (_PRODUCT_ROLES.get(node.get('registration_id'))
            or ('professional_business' if layer == 'professional_business' else None))

def provider_text(node):
    # Expose these names only for authenticated product registrations, not for
    # arbitrary module names or labels that happen to look like a service ID.
    return _PROVIDER_TEXT.get(node.get('registration_id')) if node['module_name'] == 'local-extension' else None
