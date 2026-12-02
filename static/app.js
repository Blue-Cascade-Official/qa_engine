
const API = "/api";

let workflows = [];
let selectedWorkflowId = null;

const AGENT_DEFS = [
    { key: "qa", label: "QA Agent", statusKey: "qa" },
    { key: "fix", label: "Fix Agent", statusKey: "fix_proposal" },
    { key: "build", label: "Build Agent", statusKey: "build" },
    { key: "test", label: "Test Generation", statusKey: "test_proposal" },
    { key: "retest", label: "Retesting Agent", statusKey: "retest" },
    { key: "security", label: "Security Agent", statusKey: "security" }
];

/* =========================================
   API REQUEST HANDLER
========================================= */

async function apiRequest(path, options = {}) {
    const response = await fetch(`${API}${path}`, {
        ...options,
        headers: {
            "Content-Type": "application/json",
            ...(options.headers || {})
        }
    });

    const raw = await response.text();

    let data = {};

    try {
        data = raw ? JSON.parse(raw) : {};
    } catch (error) {
        console.error("Invalid server response:", raw);

        throw new Error(
            "Server returned an invalid JSON response."
        );
    }

    if (!response.ok) {
        throw new Error(
            data.detail ||
            data.message ||
            `Request failed (${response.status})`
        );
    }

    return data;
}


/* =========================================
   RESPONSE HELPERS
========================================= */

function extractWorkflowId(data) {
    if (!data || typeof data !== "object") {
        return null;
    }

    return (
        data.workflow_id ||
        data.id ||
        data.data?.workflow_id ||
        data.data?.id ||
        data.workflow?.workflow_id ||
        data.workflow?.id ||
        null
    );
}

function extractWorkflowList(data) {
    if (Array.isArray(data)) {
        return data;
    }

    if (Array.isArray(data.workflows)) {
        return data.workflows;
    }

    if (Array.isArray(data.data)) {
        return data.data;
    }

    if (Array.isArray(data.data?.workflows)) {
        return data.data.workflows;
    }

    return [];
}

function workflowState(workflow) {
    const state = workflow?.state_json;

    if (state && typeof state === "object") {
        return state;
    }

    return {};
}

function collectFindings(workflow) {
    const state = workflowState(workflow);
    const findings = [];

    const qaFindings = state.qa?.findings;
    if (Array.isArray(qaFindings)) {
        findings.push(...qaFindings);
    }

    const reportFindings = state.report?.qa_findings;
    if (Array.isArray(reportFindings) && !qaFindings) {
        findings.push(...reportFindings);
    }

    const securityFindings = state.security?.findings;
    if (Array.isArray(securityFindings)) {
        for (const item of securityFindings) {
            findings.push({
                ...item,
                source: item.source || "security"
            });
        }
    }

    return findings;
}


/* =========================================
   DOM HELPERS
========================================= */

function getElement(...ids) {
    for (const id of ids) {
        const element = document.getElementById(id);

        if (element) {
            return element;
        }
    }

    return null;
}

function escapeHtml(value) {
    return String(value ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

function showToast(message) {
    const toast = getElement("toast");

    if (!toast) {
        console.log(message);
        return;
    }

    toast.textContent = message;
    toast.classList.add("show");

    window.clearTimeout(showToast._timer);
    showToast._timer = window.setTimeout(() => {
        toast.classList.remove("show");
    }, 3200);
}

function setText(id, value) {
    const element = getElement(id);

    if (element) {
        element.textContent = value;
    }
}


/* =========================================
   NAVIGATION
========================================= */

function showSection(sectionId) {
    const sections = document.querySelectorAll(".page-section");

    sections.forEach((section) => {
        section.hidden = section.id !== sectionId;
    });

    document.querySelectorAll(".nav-link").forEach((link) => {
        link.classList.toggle(
            "active",
            link.dataset.section === sectionId
        );
    });

    const titles = {
        overview: "Quality overview",
        workflows: "Workflows",
        agents: "Agent control",
        findings: "Bug findings",
        approvals: "Approval center",
        reports: "QA reports",
        workflowDetail: "Workflow details"
    };

    setText("pageName", (sectionId || "overview").toUpperCase());
    setText("pageTitle", titles[sectionId] || "Quality overview");
}

function syncHash() {
    const hash = (window.location.hash || "#overview").slice(1);
    const allowed = new Set([
        "overview",
        "workflows",
        "agents",
        "findings",
        "approvals",
        "reports",
        "workflowDetail"
    ]);

    showSection(allowed.has(hash) ? hash : "overview");
}


/* =========================================
   LOAD ALL WORKFLOWS
========================================= */

async function loadWorkflows() {
    try {
        const data = await apiRequest("/workflows");

        workflows = extractWorkflowList(data);

        // #region agent log
        fetch('http://127.0.0.1:7515/ingest/747c7507-0d23-414b-a4ef-8b041e2eaa7f',{method:'POST',headers:{'Content-Type':'application/json','X-Debug-Session-Id':'5eaa0b'},body:JSON.stringify({sessionId:'5eaa0b',runId:'post-fix',hypothesisId:'C',location:'app.js:loadWorkflows',message:'workflows loaded for dashboard',data:{count:workflows.length},timestamp:Date.now()})}).catch(()=>{});
        // #endregion

        renderWorkflows(workflows);
        refreshDashboard();

        return workflows;

    } catch (error) {
        console.error("Unable to load workflows:", error);
        showToast(error.message || "Unable to load workflows.");
        return [];
    }
}


/* =========================================
   RENDER WORKFLOW LIST
========================================= */

function renderWorkflows(items) {
    const container = getElement("workflowTable");

    // #region agent log
    fetch('http://127.0.0.1:7515/ingest/747c7507-0d23-414b-a4ef-8b041e2eaa7f',{method:'POST',headers:{'Content-Type':'application/json','X-Debug-Session-Id':'5eaa0b'},body:JSON.stringify({sessionId:'5eaa0b',runId:'post-fix',hypothesisId:'C',location:'app.js:renderWorkflows',message:'renderWorkflows container lookup',data:{itemCount:Array.isArray(items)?items.length:null,foundContainer:Boolean(container),foundId:container?container.id:null,hasWorkflowTable:Boolean(document.getElementById('workflowTable'))},timestamp:Date.now()})}).catch(()=>{});
    // #endregion

    setText(
        "workflowCount",
        `${items.length} workflow${items.length === 1 ? "" : "s"}`
    );

    if (!container) {
        return;
    }

    if (!items.length) {
        container.innerHTML = `<div class="empty-state">No workflows yet.</div>`;
        return;
    }

    const rows = items.map((workflow) => {
        const id = extractWorkflowId(workflow);
        const repo = escapeHtml(
            workflow.repository_url ||
            workflowState(workflow).local_path ||
            "Repository"
        );
        const status = escapeHtml(workflow.status || "unknown");

        return `
            <tr>
                <td><code>${escapeHtml(id)}</code></td>
                <td>${repo}</td>
                <td><span class="status-chip">${status}</span></td>
                <td>${escapeHtml(workflow.branch || "-")}</td>
                <td>${escapeHtml(workflow.updated_at || workflow.created_at || "-")}</td>
                <td>
                    <button class="btn btn-quiet" data-action="view" data-id="${escapeHtml(id)}">View</button>
                    ${
                        workflow.status === "awaiting_approval"
                            ? `<button class="btn btn-primary" data-action="approve" data-id="${escapeHtml(id)}">Approve</button>
                               <button class="btn btn-danger" data-action="reject" data-id="${escapeHtml(id)}">Reject</button>`
                            : ""
                    }
                    <button class="btn btn-quiet" data-action="delete" data-id="${escapeHtml(id)}">Delete</button>
                </td>
            </tr>
        `;
    }).join("");

    container.innerHTML = `
        <table class="data-table">
            <thead>
                <tr>
                    <th>ID</th>
                    <th>Repository</th>
                    <th>Status</th>
                    <th>Branch</th>
                    <th>Updated</th>
                    <th>Actions</th>
                </tr>
            </thead>
            <tbody>${rows}</tbody>
        </table>
    `;

    container.querySelectorAll("button[data-action]").forEach((button) => {
        button.addEventListener("click", async () => {
            const id = button.dataset.id;
            const action = button.dataset.action;

            if (action === "view") {
                await loadWorkflowDetails(id);
                return;
            }

            if (action === "approve") {
                await approveWorkflow(id, true);
                return;
            }

            if (action === "reject") {
                await approveWorkflow(id, false);
                return;
            }

            if (action === "delete") {
                await cancelWorkflow(id);
            }
        });
    });
}


/* =========================================
   DASHBOARD REFRESH
========================================= */

function refreshDashboard() {
    const pending = workflows.filter(
        (item) => item.status === "awaiting_approval"
    );

    let bugCount = 0;
    let criticalCount = 0;
    const withReports = [];

    for (const workflow of workflows) {
        const findings = collectFindings(workflow);
        bugCount += findings.length;
        criticalCount += findings.filter(
            (item) => String(item.severity || "").toLowerCase() === "critical"
        ).length;

        if (workflowState(workflow).report || workflow.status === "completed") {
            withReports.push(workflow);
        }
    }

    setText("statWorkflows", String(workflows.length));
    setText("statBugs", String(bugCount));
    setText("statCritical", String(criticalCount));
    setText("statApprovals", String(pending.length));

    const badge = getElement("approvalBadge");
    if (badge) {
        if (pending.length) {
            badge.hidden = false;
            badge.textContent = String(pending.length);
        } else {
            badge.hidden = true;
        }
    }

    // #region agent log
    fetch('http://127.0.0.1:7515/ingest/747c7507-0d23-414b-a4ef-8b041e2eaa7f',{method:'POST',headers:{'Content-Type':'application/json','X-Debug-Session-Id':'5eaa0b'},body:JSON.stringify({sessionId:'5eaa0b',runId:'post-fix',hypothesisId:'D',location:'app.js:refreshDashboard',message:'dashboard stats refreshed',data:{workflows:workflows.length,bugs:bugCount,critical:criticalCount,pending:pending.length,reports:withReports.length},timestamp:Date.now()})}).catch(()=>{});
    // #endregion

    renderRecentWorkflows(workflows.slice(0, 6));
    renderApprovals(pending);
    renderReports(withReports);
    renderAgentPanels(workflows);
    populateFindingSelector(workflows);
}

function renderRecentWorkflows(items) {
    const container = getElement("recentWorkflows");

    if (!container) {
        return;
    }

    if (!items.length) {
        container.innerHTML = `<div class="empty-state">No workflows yet.</div>`;
        return;
    }

    container.innerHTML = items.map((workflow) => {
        const id = extractWorkflowId(workflow);
        const repo = escapeHtml(
            workflow.repository_url || "Repository"
        );

        return `
            <button class="recent-item" data-id="${escapeHtml(id)}">
                <div>
                    <b>${repo}</b>
                    <small>${escapeHtml(workflow.status || "unknown")}</small>
                </div>
                <span>${escapeHtml(id).slice(0, 8)}</span>
            </button>
        `;
    }).join("");

    container.querySelectorAll("button[data-id]").forEach((button) => {
        button.addEventListener("click", () => {
            loadWorkflowDetails(button.dataset.id);
        });
    });
}

function renderApprovals(pending) {
    const container = getElement("approvalList");

    if (!container) {
        return;
    }

    if (!pending.length) {
        container.innerHTML = `<div class="empty-state">No pending approvals.</div>`;
        return;
    }

    container.innerHTML = pending.map((workflow) => {
        const id = extractWorkflowId(workflow);
        const state = workflowState(workflow);
        const proposal =
            state.fix_proposal ||
            state.test_proposal ||
            {};

        return `
            <section class="panel">
                <div class="panel-heading">
                    <div>
                        <h3>${escapeHtml(workflow.repository_url || "Workflow")}</h3>
                        <small class="muted">${escapeHtml(id)}</small>
                    </div>
                    <span class="status-chip status-warning">AWAITING APPROVAL</span>
                </div>
                <pre class="code-block">${escapeHtml(JSON.stringify(proposal, null, 2).slice(0, 4000))}</pre>
                <div class="top-actions">
                    <button class="btn btn-primary" data-action="approve" data-id="${escapeHtml(id)}">Approve</button>
                    <button class="btn btn-danger" data-action="reject" data-id="${escapeHtml(id)}">Reject</button>
                    <button class="btn btn-quiet" data-action="view" data-id="${escapeHtml(id)}">Inspect</button>
                </div>
            </section>
        `;
    }).join("");

    container.querySelectorAll("button[data-action]").forEach((button) => {
        button.addEventListener("click", async () => {
            const id = button.dataset.id;

            if (button.dataset.action === "view") {
                await loadWorkflowDetails(id);
                return;
            }

            await approveWorkflow(
                id,
                button.dataset.action === "approve"
            );
        });
    });
}

function renderReports(items) {
    const container = getElement("reportList");

    if (!container) {
        return;
    }

    if (!items.length) {
        container.innerHTML = `<div class="empty-state">No reports available yet.</div>`;
        return;
    }

    container.innerHTML = items.map((workflow) => {
        const id = extractWorkflowId(workflow);
        const report = workflowState(workflow).report || {
            status: workflow.status,
            note: "Full report object not stored yet."
        };

        return `
            <article class="panel">
                <div class="panel-heading">
                    <div>
                        <h3>${escapeHtml(workflow.repository_url || "Workflow report")}</h3>
                        <small class="muted">${escapeHtml(id)}</small>
                    </div>
                    <button class="btn btn-quiet" data-download="${escapeHtml(id)}">Export JSON</button>
                </div>
                <pre class="code-block">${escapeHtml(JSON.stringify(report, null, 2).slice(0, 3500))}</pre>
            </article>
        `;
    }).join("");

    container.querySelectorAll("button[data-download]").forEach((button) => {
        button.addEventListener("click", () => {
            const workflow = workflows.find(
                (item) => extractWorkflowId(item) === button.dataset.download
            );

            if (!workflow) {
                return;
            }

            const blob = new Blob(
                [JSON.stringify(workflowState(workflow).report || workflow, null, 2)],
                { type: "application/json" }
            );
            const url = URL.createObjectURL(blob);
            const link = document.createElement("a");
            link.href = url;
            link.download = `nexus-report-${button.dataset.download}.json`;
            link.click();
            URL.revokeObjectURL(url);
        });
    });
}

function renderAgentPanels(items) {
    const overview = getElement("overviewAgents");
    const directory = getElement("agentDirectory");

    const latest = items[0];
    const state = latest ? workflowState(latest) : {};

    const cards = AGENT_DEFS.map((agent) => {
        const present = latest ? Boolean(state[agent.statusKey]) : false;
        const status = !latest
            ? "idle"
            : present
                ? "completed"
                : (latest.status || "running");

        return `
            <article class="panel">
                <div class="panel-heading">
                    <div>
                        <span class="section-kicker">${escapeHtml(agent.key.toUpperCase())}</span>
                        <h3>${escapeHtml(agent.label)}</h3>
                    </div>
                    <span class="status-chip">${escapeHtml(status)}</span>
                </div>
                <p class="muted">Based on the latest workflow state.</p>
            </article>
        `;
    }).join("");

    if (overview) {
        overview.innerHTML = cards;
    }

    if (directory) {
        directory.innerHTML = cards;
    }
}

function populateFindingSelector(items) {
    const select = getElement("findingWorkflow");

    if (!select) {
        return;
    }

    const current = select.value;

    select.innerHTML = `<option value="">Select workflow</option>` +
        items.map((workflow) => {
            const id = extractWorkflowId(workflow);
            return `<option value="${escapeHtml(id)}">${escapeHtml(workflow.repository_url || id)}</option>`;
        }).join("");

    if (current) {
        select.value = current;
        renderFindingsForWorkflow(current);
    }
}

function renderFindingsForWorkflow(workflowId) {
    const container = getElement("findingsList");
    const workflow = workflows.find(
        (item) => extractWorkflowId(item) === workflowId
    );

    if (!container) {
        return;
    }

    if (!workflow) {
        container.innerHTML = `<div class="empty-state">Select a workflow to view its findings.</div>`;
        setText("findingCount", "0 findings");
        return;
    }

    const findings = collectFindings(workflow);
    setText(
        "findingCount",
        `${findings.length} finding${findings.length === 1 ? "" : "s"}`
    );

    if (!findings.length) {
        container.innerHTML = `<div class="empty-state">No findings recorded for this workflow.</div>`;
        return;
    }

    container.innerHTML = findings.map((finding) => `
        <article class="panel">
            <div class="panel-heading">
                <div>
                    <h3>${escapeHtml(finding.issue || finding.title || "Finding")}</h3>
                    <small class="muted">${escapeHtml(finding.file || finding.affected_file || "unknown file")}</small>
                </div>
                <span class="status-chip">${escapeHtml(finding.severity || "info")}</span>
            </div>
            <p>${escapeHtml(finding.evidence || finding.detail || finding.recommendation || "")}</p>
        </article>
    `).join("");
}


/* =========================================
   LOAD WORKFLOW DETAILS
========================================= */

async function loadWorkflowDetails(workflowId) {
    if (!workflowId) {
        showToast("Missing workflow ID.");
        return;
    }

    try {
        const data = await apiRequest(
            `/workflows/${encodeURIComponent(workflowId)}`
        );

        selectedWorkflowId = workflowId;

        const detail = getElement("detailContent");
        const subtitle = getElement("detailSubtitle");

        if (subtitle) {
            subtitle.textContent =
                data.workflow?.repository_url ||
                workflowId;
        }

        if (detail) {
            detail.innerHTML = `
                <section class="panel">
                    <div class="panel-heading">
                        <h3>Workflow snapshot</h3>
                        <span class="status-chip">${escapeHtml(data.workflow?.status || "unknown")}</span>
                    </div>
                    <pre class="code-block">${escapeHtml(JSON.stringify(data, null, 2))}</pre>
                </section>
            `;
        }

        window.location.hash = "#workflowDetail";
        showSection("workflowDetail");

        return data;

    } catch (error) {
        console.error("Workflow details error:", error);
        showToast(error.message);
    }
}


/* =========================================
   APPROVE OR REJECT WORKFLOW
========================================= */

async function approveWorkflow(
    workflowId,
    approved,
    comment = ""
) {
    if (!workflowId) {
        showToast("Missing workflow ID for approval.");
        return;
    }

    try {
        const data = await apiRequest(
            `/workflows/${encodeURIComponent(workflowId)}/approval`,
            {
                method: "POST",
                body: JSON.stringify({
                    approved,
                    comment
                })
            }
        );

        showToast(
            approved
                ? "Approval accepted."
                : "Rejection accepted."
        );

        await loadWorkflows();
        return data;

    } catch (error) {
        console.error("Approval error:", error);
        showToast(error.message);
    }
}


/* =========================================
   CANCEL WORKFLOW
========================================= */

async function cancelWorkflow(workflowId) {
    if (!workflowId) {
        showToast("Missing workflow ID for cancellation.");
        return;
    }

    if (!confirm("Delete this workflow record?")) {
        return;
    }

    try {
        const data = await apiRequest(
            `/workflows/${encodeURIComponent(workflowId)}`,
            { method: "DELETE" }
        );

        showToast("Workflow deleted.");
        await loadWorkflows();
        return data;

    } catch (error) {
        console.error("Cancellation error:", error);
        showToast(error.message);
    }
}


/* =========================================
   HEALTH CHECK
========================================= */

async function checkHealth() {
    const status = getElement("connectionStatus");

    try {
        const data = await apiRequest("/health");

        if (status) {
            status.textContent =
                data.status === "online"
                    ? "Connected"
                    : "Degraded";
        }

    } catch (error) {
        if (status) {
            status.textContent = "Offline";
        }
    }
}


/* =========================================
   DASHBOARD INITIALIZATION
========================================= */

function initializeDashboard() {
    console.log("Initializing NEXUS QA dashboard...");

    // #region agent log
    fetch('http://127.0.0.1:7515/ingest/747c7507-0d23-414b-a4ef-8b041e2eaa7f',{method:'POST',headers:{'Content-Type':'application/json','X-Debug-Session-Id':'5eaa0b'},body:JSON.stringify({sessionId:'5eaa0b',runId:'post-fix',hypothesisId:'B',location:'app.js:initializeDashboard',message:'dashboard init without duplicate create handler',data:{statWorkflows:Boolean(document.getElementById('statWorkflows')),workflowTable:Boolean(document.getElementById('workflowTable')),runForm:Boolean(document.getElementById('runForm'))},timestamp:Date.now()})}).catch(()=>{});
    // #endregion

    document.querySelectorAll(".nav-link").forEach((link) => {
        link.addEventListener("click", (event) => {
            event.preventDefault();
            window.location.hash = `#${link.dataset.section}`;
            syncHash();
        });
    });

    window.addEventListener("hashchange", syncHash);

    const refreshBtn = getElement("refreshBtn");
    if (refreshBtn) {
        refreshBtn.addEventListener("click", () => {
            loadWorkflows();
            checkHealth();
        });
    }

    const findingSelect = getElement("findingWorkflow");
    if (findingSelect) {
        findingSelect.addEventListener("change", () => {
            renderFindingsForWorkflow(findingSelect.value);
        });
    }

    syncHash();
    checkHealth();
    loadWorkflows();

    console.log("NEXUS QA dashboard initialized successfully.");
}


/* =========================================
   GLOBAL FUNCTION EXPORTS
========================================= */

window.loadWorkflows = loadWorkflows;
window.loadWorkflowDetails = loadWorkflowDetails;
window.approveWorkflow = approveWorkflow;
window.cancelWorkflow = cancelWorkflow;
window.refreshDashboard = refreshDashboard;
window.showToast = showToast;


/* =========================================
   START APPLICATION
========================================= */

if (document.readyState === "loading") {
    document.addEventListener(
        "DOMContentLoaded",
        initializeDashboard,
        { once: true }
    );
} else {
    initializeDashboard();
}
