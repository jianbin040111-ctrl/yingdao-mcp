import { getAuthStatus } from './lib/auth.mjs';
import {
  batchCreateTasks,
  batchDeleteTasks,
  batchUpdateTasks,
  findCompanyErrors,
  getJobDiagnosis,
  getTaskConfig,
  listRobotConfigs,
  manageTaskJobs,
  retryTaskJobs,
  searchTenants,
} from './lib/connector.mjs';
import { ensureCollaborator } from './lib/console.mjs';
import { resolveActivityNames, runShadowBotUi } from './lib/shadowbot_client.mjs';

const SERVER_INFO = { name: 'yingdao-ops-mcp', version: '1.0.0' };
const PROTOCOL_VERSION = '2025-03-26';

const TOOLS = [
  {
    name: 'ops_health_check',
    description:
      'Check .env configuration and optionally verify direct API login for Yingdao Connector and Yingdao Console. Never returns raw passwords or tokens.',
    inputSchema: {
      type: 'object',
      properties: {
        test_login: {
          type: 'boolean',
          description: 'Whether to perform live login checks if credentials are configured (default true).',
        },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'connector_search_tenants',
    description:
      'Search Yingdao Connector companies (tenants) and their spaces by company name via the official admin API (not limited by the monitor Feishu ledger).',
    inputSchema: {
      type: 'object',
      properties: {
        tenant_name: { type: 'string', description: 'Company name keyword.' },
        page: { type: 'integer', description: 'Page number (default 1).' },
        size: { type: 'integer', description: 'Page size (default 20).' },
      },
      required: ['tenant_name'],
      additionalProperties: false,
    },
  },
  {
    name: 'connector_find_errors',
    description:
      'One-shot lookup of abnormal connector jobs for a company (by company_name or tenant_id/space_id) with automatic error triage (ops / element / code) and failing app summary.',
    inputSchema: {
      type: 'object',
      properties: {
        company_name: { type: 'string', description: 'Company name keyword (optional if tenant_id is provided).' },
        tenant_id: { type: 'string', description: 'Explicit tenantId.' },
        space_id: { type: 'string', description: 'Explicit spaceId.' },
        space_name: { type: 'string', description: 'Optional space name filter when resolving tenant/space.' },
        run_date: { type: 'string', description: 'Run date YYYY-MM-DD (defaults to today in Asia/Shanghai).' },
        status: {
          type: 'string',
          description: 'Job status filter: all_errors (default: abnormal + shop_disappear), abnormal, shop_disappear, no_data, running, pending, complete, cancel.',
        },
        keyword: { type: 'string', description: 'Optional keyword filter over jobId, appName, taskName, shopName, errorMsg.' },
        size: { type: 'integer', description: 'Max jobs fetched per status (default 50, max 100).' },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'connector_job_diagnosis',
    description:
      'One-shot job diagnosis: fetch run-records and paginated RPA logs, extract chained Traceback / _block / line / XPath / activity_<id>, and resolve local instruction pack names.',
    inputSchema: {
      type: 'object',
      properties: {
        tenant_id: { type: 'string', description: 'Tenant ID of the company.' },
        space_id: { type: 'string', description: 'Space ID.' },
        job_id: { type: 'string', description: 'Task job ID.' },
        max_log_pages: { type: 'integer', description: 'Maximum log pages (200 rows/page, default 5, max 10).' },
      },
      required: ['tenant_id', 'space_id', 'job_id'],
      additionalProperties: false,
    },
  },
  {
    name: 'connector_list_robot_configs',
    description:
      'Read-only overview of a company/space connector /task configuration page: robots, time slots, robot-bound task schedules, and optional shops/storages/alarm configs. Passwords, secrets, tokens, and webhooks are always redacted.',
    inputSchema: {
      type: 'object',
      properties: {
        company_name: { type: 'string', description: 'Company name keyword (optional if tenant_id is provided).' },
        tenant_id: { type: 'string', description: 'Explicit tenantId.' },
        space_id: { type: 'string', description: 'Explicit spaceId.' },
        space_name: { type: 'string', description: 'Optional space name filter.' },
        keyword: { type: 'string', description: 'Optional filter over taskId, name, appName, shopName, account.' },
        include_tasks: { type: 'boolean', description: 'Include robot-bound tasks and schedule fields (default true).' },
        include_shops: { type: 'boolean', description: 'Include enterprise shops list (default false).' },
        include_storages: { type: 'boolean', description: 'Include enterprise storage targets with secrets redacted (default false).' },
        include_alarm: { type: 'boolean', description: 'Include enterprise alarm config with webhooks/secrets redacted (default false).' },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'connector_get_task_config',
    description:
      'Read-only full inspection of one connector task drawer (all config tabs): task custom params, extra params, app default input params, storage config, retry config, and robot/trigger schedule binding. All passwords, secrets, tokens, and webhooks are strictly redacted.',
    inputSchema: {
      type: 'object',
      properties: {
        tenant_id: { type: 'string', description: 'Tenant ID of the company.' },
        space_id: { type: 'string', description: 'Space ID.' },
        task_id: { type: 'string', description: 'Task ID.' },
        app_id: { type: 'string', description: 'Optional platformAppId (auto-inferred from robot binding if omitted).' },
      },
      required: ['tenant_id', 'space_id', 'task_id'],
      additionalProperties: false,
    },
  },
  {
    name: 'connector_retry_jobs',
    description:
      'Write action: trigger retry for specific connector taskJobIds via PATCH /connector/admin/task-jobs/retry (deduplicated numeric IDs, max 50 per call). Only invoke after the user asks or confirms retrying those specific jobs.',
    inputSchema: {
      type: 'object',
      properties: {
        tenant_id: { type: 'string', description: 'Tenant ID of the company.' },
        space_id: { type: 'string', description: 'Space ID.' },
        job_ids: {
          type: 'array',
          items: { type: 'string' },
          minItems: 1,
          maxItems: 50,
          description: 'List of numeric taskJobId strings to retry.',
        },
      },
      required: ['tenant_id', 'space_id', 'job_ids'],
      additionalProperties: false,
    },
  },
  {
    name: 'connector_batch_create_tasks',
    description:
      'High-risk write action (dry_run=true by default): bulk preview and create connector tasks (from app_id + shop_ids, or copy_task_ids + shop_ids). Always previews via official batch-preview/batch-copy-preview first; max 50 tasks. Executing requires BOTH dry_run=false AND confirm=true after user confirmation.',
    inputSchema: {
      type: 'object',
      properties: {
        tenant_id: { type: 'string', description: 'Tenant ID of the company.' },
        space_id: { type: 'string', description: 'Space ID.' },
        app_id: { type: 'string', description: 'Numeric platformAppId for create mode (mutually exclusive with copy_task_ids).' },
        copy_task_ids: { type: 'array', items: { type: 'string' }, description: 'Existing task IDs for copy mode (mutually exclusive with app_id).' },
        shop_ids: { type: 'array', items: { type: 'string' }, minItems: 1, maxItems: 50, description: 'Target shop IDs.' },
        storage_ids: { type: 'array', items: { type: 'string' }, description: 'Enterprise storage IDs.' },
        extra_storages: {
          type: 'array',
          items: {
            type: 'object',
            properties: {
              storageType: { type: 'string' },
              storageAddress: { type: 'string' },
            },
            additionalProperties: false,
          },
          description: 'Optional extra storage entries.',
        },
        param_overrides: { type: 'object', description: 'Optional map of input param name -> value override.' },
        task_name_map: { type: 'object', description: 'Optional map of shopId -> custom task name.' },
        auto_run: { type: 'boolean', description: 'Whether to auto-run after creation (default false).' },
        dry_run: { type: 'boolean', description: 'Preview only without creating (default true).' },
        confirm: { type: 'boolean', description: 'Must be true together with dry_run=false to execute.' },
      },
      required: ['tenant_id', 'space_id', 'shop_ids'],
      additionalProperties: false,
    },
  },
  {
    name: 'connector_batch_delete_tasks',
    description:
      'High-risk irreversible write action (dry_run=true by default): delete connector tasks by task_ids (max 50) OR by platform_app_id (+ optional shop_id) group. Executing requires BOTH dry_run=false AND confirm=true after user confirmation.',
    inputSchema: {
      type: 'object',
      properties: {
        tenant_id: { type: 'string', description: 'Tenant ID of the company.' },
        space_id: { type: 'string', description: 'Space ID.' },
        task_ids: { type: 'array', items: { type: 'string' }, maxItems: 50, description: 'Numeric task IDs to delete (mutually exclusive with platform_app_id).' },
        platform_app_id: { type: 'string', description: 'Delete entire app task group (mutually exclusive with task_ids).' },
        shop_id: { type: 'string', description: 'Optional shop ID filter when deleting by platform_app_id.' },
        dry_run: { type: 'boolean', description: 'Preview affected tasks without deleting (default true).' },
        confirm: { type: 'boolean', description: 'Must be true together with dry_run=false to execute.' },
      },
      required: ['tenant_id', 'space_id'],
      additionalProperties: false,
    },
  },
  {
    name: 'connector_batch_update_tasks',
    description:
      'High-risk write action (dry_run=true by default): batch update connector task settings (enable, disable, set_time_slot, change_robot, set_params, set_extra_params, set_storage, set_retry, rename). Max 50 tasks. Executing requires BOTH dry_run=false AND confirm=true after user confirmation.',
    inputSchema: {
      type: 'object',
      properties: {
        tenant_id: { type: 'string', description: 'Tenant ID of the company.' },
        space_id: { type: 'string', description: 'Space ID.' },
        operation: {
          type: 'string',
          enum: ['enable', 'disable', 'set_time_slot', 'change_robot', 'set_params', 'set_extra_params', 'set_storage', 'set_retry', 'rename'],
          description: 'Setting update operation.',
        },
        task_ids: { type: 'array', items: { type: 'string' }, minItems: 1, maxItems: 50, description: 'Target numeric task IDs.' },
        time_slot_id: { type: 'string', description: 'Required for set_time_slot.' },
        robot_id: { type: 'string', description: 'Required for change_robot.' },
        params: { type: 'array', description: 'Required for set_params (array matching displayTaskParam format).' },
        extra_params: { type: 'object', description: 'Required for set_extra_params.' },
        storage_ids: { type: 'array', items: { type: 'string' }, description: 'Enterprise storage IDs for set_storage.' },
        extra_storages: { type: 'array', description: 'Extra storages for set_storage.' },
        retry_config: {
          type: 'object',
          description: 'Required for set_retry: { maxCount: 0..20, interval: 1..1440, matchType?: "all"|"error_remark", keywords?: string[] }.',
        },
        new_name: { type: 'string', description: 'Required for rename (single task only).' },
        dry_run: { type: 'boolean', description: 'Preview only without modifying (default true).' },
        confirm: { type: 'boolean', description: 'Must be true together with dry_run=false to execute.' },
      },
      required: ['tenant_id', 'space_id', 'operation', 'task_ids'],
      additionalProperties: false,
    },
  },
  {
    name: 'connector_manage_task_jobs',
    description:
      'Write action (dry_run=true by default): historical backfill rerun (max 31-day span per official limit), update job priority (1=高, 2=中, 3=低), or cancel queued jobs. Executing requires BOTH dry_run=false AND confirm=true after user confirmation.',
    inputSchema: {
      type: 'object',
      properties: {
        tenant_id: { type: 'string', description: 'Tenant ID of the company.' },
        space_id: { type: 'string', description: 'Space ID.' },
        action: { type: 'string', enum: ['rerun', 'set_priority', 'cancel'], description: 'Action to perform.' },
        task_id: { type: 'string', description: 'Required for rerun (numeric task ID).' },
        start_date: { type: 'string', description: 'Required for rerun (YYYY-MM-DD).' },
        end_date: { type: 'string', description: 'Required for rerun (YYYY-MM-DD, span <= 31 days).' },
        job_ids: { type: 'array', items: { type: 'string' }, maxItems: 50, description: 'Required for set_priority or cancel.' },
        priority: { type: 'integer', enum: [1, 2, 3], description: 'Required for set_priority: 1 (高), 2 (中), 3 (低).' },
        reason: { type: 'string', description: 'Required for cancel.' },
        dry_run: { type: 'boolean', description: 'Preview only without executing (default true).' },
        confirm: { type: 'boolean', description: 'Must be true together with dry_run=false to execute.' },
      },
      required: ['tenant_id', 'space_id', 'action'],
      additionalProperties: false,
    },
  },
  {
    name: 'console_ensure_collaborator',
    description:
      'Search a connector app or instruction pack in Yingdao Console (excluding --副本 unless requested), check if the current Console user is already owner/collaborator, and auto-add if missing.',
    inputSchema: {
      type: 'object',
      properties: {
        app_name: { type: 'string', description: 'Exact or keyword name of the app or instruction pack.' },
        app_id: { type: 'string', description: 'Optional explicit appId.' },
        app_type: {
          type: 'string',
          enum: ['', 'app', 'activity'],
          description: 'Optional filter: "app" (connector app) or "activity" (instruction pack).',
        },
        include_copies: { type: 'boolean', description: 'Include --副本 entries (default false).' },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'resolve_activity_name',
    description:
      'Read-only scan of local ShadowBot package.json files to map activity_<id> hashes or connector app names to exact instruction pack display names.',
    inputSchema: {
      type: 'object',
      properties: {
        activity_ids: {
          type: 'array',
          items: { type: 'string' },
          description: 'Optional list of activity_<id> identifiers to resolve.',
        },
        app_name_query: {
          type: 'string',
          description: 'Optional connector app name keyword to inspect its activity dependencies.',
        },
      },
      additionalProperties: false,
    },
  },
  {
    name: 'shadowbot_client_action',
    description:
      'Control local ShadowBot.Shell client via UIAutomation/simulated mouse click when Studio MCP (xbot-bash) is unavailable or switching between apps/instruction packs. Always distinguish section="app" (我开发的应用) vs section="activity" (我开发的指令). Verify has_unsaved_changes=false via xbot-bash app info before using close-studio or auto_close_studio=true.',
    inputSchema: {
      type: 'object',
      properties: {
        action: {
          type: 'string',
          enum: ['inspect', 'click-tab', 'switch-section', 'search-open', 'close-studio'],
          description: 'inspect (read-only), click-tab, switch-section, search-open, or close-studio (closes idle Studio Designer to return to main list).',
        },
        section: {
          type: 'string',
          enum: ['', 'app', 'acquired', 'activity'],
          description: 'Left sidebar section: "app" (我开发的应用), "acquired" (我获取的应用), or "activity" (我开发的指令). Required when distinguishing apps vs instruction packs.',
        },
        query: { type: 'string', description: 'App or instruction pack name for search-open.' },
        tab_index: { type: 'integer', description: 'Optional 0-based top tab index.' },
        wait_ms: { type: 'integer', description: 'Wait time in ms after search (default 1500).' },
        auto_close_studio: {
          type: 'boolean',
          description: 'If true and Studio Designer is currently open, close it first to return to main list (only pass true after confirming has_unsaved_changes=false).',
        },
      },
      required: ['action'],
      additionalProperties: false,
    },
  },
];

async function handleToolCall(name, args = {}) {
  switch (name) {
    case 'ops_health_check':
      return getAuthStatus({ testLogin: args.test_login !== false });
    case 'connector_search_tenants':
      return searchTenants(args.tenant_name, args.page || 1, args.size || 20);
    case 'connector_find_errors':
      return findCompanyErrors({
        companyName: args.company_name || '',
        tenantId: args.tenant_id || '',
        spaceId: args.space_id || '',
        spaceName: args.space_name || '',
        runDate: args.run_date || '',
        status: args.status || 'all_errors',
        keyword: args.keyword || '',
        size: args.size || 50,
      });
    case 'connector_job_diagnosis':
      return getJobDiagnosis({
        tenantId: args.tenant_id,
        spaceId: args.space_id,
        jobId: args.job_id,
        maxLogPages: args.max_log_pages || 5,
      });
    case 'connector_list_robot_configs':
      return listRobotConfigs({
        companyName: args.company_name || '',
        tenantId: args.tenant_id || '',
        spaceId: args.space_id || '',
        spaceName: args.space_name || '',
        keyword: args.keyword || '',
        includeTasks: args.include_tasks !== false,
        includeShops: Boolean(args.include_shops),
        includeStorages: Boolean(args.include_storages),
        includeAlarm: Boolean(args.include_alarm),
      });
    case 'connector_get_task_config':
      return getTaskConfig({
        tenantId: args.tenant_id,
        spaceId: args.space_id,
        taskId: args.task_id,
        appId: args.app_id || '',
      });
    case 'connector_retry_jobs':
      return retryTaskJobs({
        tenantId: args.tenant_id,
        spaceId: args.space_id,
        jobIds: args.job_ids,
      });
    case 'connector_batch_create_tasks':
      return batchCreateTasks({
        tenantId: args.tenant_id,
        spaceId: args.space_id,
        appId: args.app_id || '',
        copyTaskIds: args.copy_task_ids || [],
        shopIds: args.shop_ids || [],
        storageIds: args.storage_ids || [],
        extraStorages: args.extra_storages || [],
        paramOverrides: args.param_overrides || null,
        taskNameMap: args.task_name_map || null,
        autoRun: Boolean(args.auto_run),
        dryRun: args.dry_run !== false,
        confirm: args.confirm === true,
      });
    case 'connector_batch_delete_tasks':
      return batchDeleteTasks({
        tenantId: args.tenant_id,
        spaceId: args.space_id,
        taskIds: args.task_ids || [],
        platformAppId: args.platform_app_id || '',
        shopId: args.shop_id || '',
        dryRun: args.dry_run !== false,
        confirm: args.confirm === true,
      });
    case 'connector_batch_update_tasks':
      return batchUpdateTasks({
        tenantId: args.tenant_id,
        spaceId: args.space_id,
        operation: args.operation,
        taskIds: args.task_ids || [],
        timeSlotId: args.time_slot_id || '',
        robotId: args.robot_id || '',
        params: args.params || null,
        extraParams: args.extra_params || null,
        storageIds: args.storage_ids || [],
        extraStorages: args.extra_storages || [],
        retryConfig: args.retry_config || null,
        newName: args.new_name || '',
        dryRun: args.dry_run !== false,
        confirm: args.confirm === true,
      });
    case 'connector_manage_task_jobs':
      return manageTaskJobs({
        tenantId: args.tenant_id,
        spaceId: args.space_id,
        action: args.action,
        taskId: args.task_id || '',
        startDate: args.start_date || '',
        endDate: args.end_date || '',
        jobIds: args.job_ids || [],
        priority: args.priority ?? null,
        reason: args.reason || '',
        dryRun: args.dry_run !== false,
        confirm: args.confirm === true,
      });
    case 'console_ensure_collaborator':
      return ensureCollaborator({
        appName: args.app_name || '',
        appId: args.app_id || '',
        appType: args.app_type || '',
        includeCopies: Boolean(args.include_copies),
      });
    case 'resolve_activity_name':
      return resolveActivityNames({
        activityIds: Array.isArray(args.activity_ids) ? args.activity_ids : [],
        appNameQuery: args.app_name_query || '',
      });
    case 'shadowbot_client_action':
      return runShadowBotUi({
        action: args.action,
        section: args.section || '',
        query: args.query || '',
        tabIndex: args.tab_index !== undefined ? args.tab_index : -1,
        waitMs: args.wait_ms || 1500,
        autoCloseStudio: Boolean(args.auto_close_studio),
      });
    default:
      throw new Error(`Unknown tool: ${name}`);
  }
}

let useContentLength = false;

function writeMessage(msg) {
  const payload = JSON.stringify(msg);
  if (useContentLength) {
    const byteLen = Buffer.byteLength(payload, 'utf8');
    process.stdout.write(`Content-Length: ${byteLen}\r\n\r\n${payload}`);
  } else {
    process.stdout.write(`${payload}\n`);
  }
}

async function handleRequest(msg) {
  const { id, method, params } = msg;
  const isNotification = id === undefined || id === null;

  if (method === 'notifications/initialized' || method === 'notifications/cancelled') {
    return;
  }

  try {
    if (method === 'initialize') {
      const clientProto = params?.protocolVersion;
      writeMessage({
        jsonrpc: '2.0',
        id,
        result: {
          protocolVersion: clientProto || PROTOCOL_VERSION,
          capabilities: { tools: {} },
          serverInfo: SERVER_INFO,
        },
      });
      return;
    }
    if (method === 'ping') {
      writeMessage({ jsonrpc: '2.0', id, result: {} });
      return;
    }
    if (method === 'tools/list') {
      writeMessage({ jsonrpc: '2.0', id, result: { tools: TOOLS } });
      return;
    }
    if (method === 'tools/call') {
      const toolName = params?.name;
      const toolArgs = params?.arguments || {};
      try {
        const result = await handleToolCall(toolName, toolArgs);
        writeMessage({
          jsonrpc: '2.0',
          id,
          result: {
            content: [{ type: 'text', text: JSON.stringify(result, null, 2) }],
            isError: false,
          },
        });
      } catch (toolErr) {
        writeMessage({
          jsonrpc: '2.0',
          id,
          result: {
            content: [{ type: 'text', text: JSON.stringify({ ok: false, error: String(toolErr?.message || toolErr) }, null, 2) }],
            isError: true,
          },
        });
      }
      return;
    }
    if (!isNotification) {
      writeMessage({
        jsonrpc: '2.0',
        id,
        error: { code: -32601, message: `Method not found: ${method}` },
      });
    }
  } catch (err) {
    if (!isNotification) {
      writeMessage({
        jsonrpc: '2.0',
        id,
        error: { code: -32603, message: String(err?.message || err) },
      });
    }
  }
}

let buffer = Buffer.alloc(0);

function processBuffer() {
  while (buffer.length > 0) {
    const headerStr = buffer.slice(0, Math.min(buffer.length, 64)).toString('ascii');
    if (/^Content-Length:/i.test(headerStr)) {
      const sepIdx = buffer.indexOf('\r\n\r\n');
      const sepLen = sepIdx !== -1 ? 4 : 2;
      const actualSep = sepIdx !== -1 ? sepIdx : buffer.indexOf('\n\n');
      if (actualSep === -1) return;

      const headerBlock = buffer.slice(0, actualSep).toString('ascii');
      const match = headerBlock.match(/Content-Length:\s*(\d+)/i);
      if (!match) {
        buffer = buffer.slice(actualSep + sepLen);
        continue;
      }
      const len = Number(match[1]);
      const msgEnd = actualSep + sepLen + len;
      if (buffer.length < msgEnd) return;

      useContentLength = true;
      const raw = buffer.slice(actualSep + sepLen, msgEnd).toString('utf8');
      buffer = buffer.slice(msgEnd);
      try {
        const msg = JSON.parse(raw);
        void handleRequest(msg);
      } catch (e) {
        process.stderr.write(`[yingdao-ops-mcp] invalid JSON: ${e.message}\n`);
      }
    } else {
      const nlIdx = buffer.indexOf('\n');
      if (nlIdx === -1) return;
      const line = buffer.slice(0, nlIdx).toString('utf8').trim();
      buffer = buffer.slice(nlIdx + 1);
      if (!line) continue;
      try {
        const msg = JSON.parse(line);
        void handleRequest(msg);
      } catch (e) {
        process.stderr.write(`[yingdao-ops-mcp] skipping non-JSON line: ${line.slice(0, 80)}\n`);
      }
    }
  }
}

process.stdin.on('data', (chunk) => {
  buffer = Buffer.concat([buffer, chunk]);
  processBuffer();
});

process.stdin.on('end', () => {
  process.exit(0);
});
