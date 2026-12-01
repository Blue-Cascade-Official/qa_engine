
const API = "/api";

let workflows = [];
let selectedWorkflowId = null;
let creatingWorkflow = false;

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

    console.log(`API RESPONSE [${path}]:`, data);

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

function showMessage(message, type = "info") {
    const element = getElement(
        "message",
        "notification",
        "statusMessage"
    );

    if (element) {
        element.textContent = message;
        element.dataset.type = type;
        element.style.display = "block";
    } else {
        console.log(`[${type}] ${message}`);
    }
}


/* =========================================
   REPOSITORY INPUT HELPERS
========================================= */

function getRepositoryUrl() {
    const input = getElement(
        "repositoryUrl",
        "githubUrl",
        "repoUrl",
        "repository_url"
    );

    return input ? input.value.trim() : "";
}

function getBranch() {
    const input = getElement(
        "branch",
        "branchName"
    );

    return input?.value.trim() || "main";
}

function validateGitHubUrl(url) {
    try {
        const parsed = new URL(url);

        const parts = parsed.pathname
            .split("/")
            .filter(Boolean);

        return (
            parsed.hostname.toLowerCase() === "github.com" &&
            parts.length >= 2
        );

    } catch {
        return false;
    }
}


/* =========================================
   CREATE WORKFLOW
========================================= */

async function createWorkflow(event) {

    if (event) {
        event.preventDefault();
    }

    // Prevent duplicate workflow creation
    if (creatingWorkflow) {
        return;
    }

    const repositoryUrl = getRepositoryUrl();

    if (!repositoryUrl) {
        showMessage(
            "Please enter a GitHub repository URL.",
            "error"
        );
        return;
    }

    if (!validateGitHubUrl(repositoryUrl)) {
        showMessage(
            "Please enter a valid GitHub repository URL.",
            "error"
        );
        return;
    }

    creatingWorkflow = true;

    const button = getElement(
        "runButton",
        "createWorkflowButton",
        "startWorkflowButton"
    );

    if (button) {
        button.disabled = true;
        button.textContent = "Starting analysis...";
    }

    showMessage(
        "Creating repository analysis workflow...",
        "info"
    );

    try {

        // Send request to backend
        const data = await apiRequest("/workflows", {
            method: "POST",

            body: JSON.stringify({
                repository_url: repositoryUrl,
                branch: getBranch()
            })
        });

        console.log(
            "Workflow creation response:",
            data
        );

        // Extract workflow ID
        const workflowId = extractWorkflowId(data);

        if (!workflowId) {

            console.error(
                "Workflow ID missing from response:",
                data
            );

            throw new Error(
                "Workflow was created, but the server response did not contain a recognizable workflow ID. Check the API response in the console."
            );
        }

        // Save selected workflow
        selectedWorkflowId = workflowId;

        // Success notification
        showMessage(
            `Workflow created successfully! ID: ${workflowId}`,
            "success"
        );

        console.log(
            "Created workflow ID:",
            workflowId
        );

        // Refresh workflow list
        await loadWorkflows();

        // Load workflow details
        if (
            typeof window.loadWorkflowDetails === "function"
        ) {
            await window.loadWorkflowDetails(workflowId);
        }

        return data;

    } catch (error) {

        console.error(
            "Workflow creation failed:",
            error
        );

        showMessage(
            error.message || "Unable to create workflow.",
            "error"
        );

    } finally {

        creatingWorkflow = false;

        if (button) {
            button.disabled = false;
            button.textContent = "Start repository analysis";
        }
    }
}


/* =========================================
   LOAD ALL WORKFLOWS
========================================= */

async function loadWorkflows() {

    try {

        const data = await apiRequest("/workflows");

        workflows = extractWorkflowList(data);

        console.log(
            "Loaded workflows:",
            workflows
        );

        renderWorkflows(workflows);

        return workflows;

    } catch (error) {

        console.error(
            "Unable to load workflows:",
            error
        );

        showMessage(
            error.message,
            "error"
        );

        return [];
    }
}


/* =========================================
   RENDER WORKFLOW LIST
========================================= */

function renderWorkflows(items) {

    const container = getElement(
        "workflowList",
        "workflowsList",
        "workflows"
    );

    if (!container) {
        return;
    }

    container.innerHTML = "";

    if (!items.length) {
        container.textContent = "No workflows found.";
        return;
    }

    items.forEach(workflow => {

        const id = extractWorkflowId(workflow);

        if (!id) {
            return;
        }

        const card = document.createElement("div");

        card.className = "workflow-card";

        // Repository title
        const title = document.createElement("h3");

        title.textContent =
            workflow.repository_url ||
            workflow.github_url ||
            workflow.repository ||
            workflow.url ||
            "Repository workflow";

        // Workflow status
        const status = document.createElement("p");

        status.textContent =
            `Status: ${workflow.status || "unknown"}`;

        // Workflow ID
        const idText = document.createElement("small");

        idText.textContent = `Workflow ID: ${id}`;

        // Details button
        const detailsButton = document.createElement("button");

        detailsButton.textContent = "View Details";

        detailsButton.addEventListener("click", () => {

            selectedWorkflowId = id;

            loadWorkflowDetails(id);

        });

        card.append(
            title,
            status,
            idText,
            detailsButton
        );

        // Approval buttons
        if (workflow.status === "awaiting_approval") {

            const approveButton =
                document.createElement("button");

            approveButton.textContent = "Approve";

            approveButton.addEventListener("click", () => {
                approveWorkflow(id, true);
            });

            const rejectButton =
                document.createElement("button");

            rejectButton.textContent = "Reject";

            rejectButton.addEventListener("click", () => {
                approveWorkflow(id, false);
            });

            card.append(
                approveButton,
                rejectButton
            );
        }

        // Cancel button
        const cancelButton =
            document.createElement("button");

        cancelButton.textContent = "Cancel";

        cancelButton.addEventListener("click", () => {
            cancelWorkflow(id);
        });

        card.appendChild(cancelButton);

        container.appendChild(card);

    });
}


/* =========================================
   LOAD WORKFLOW DETAILS
========================================= */

async function loadWorkflowDetails(workflowId) {

    if (!workflowId) {

        showMessage(
            "Missing workflow ID.",
            "error"
        );

        return;
    }

    try {

        const data = await apiRequest(
            `/workflows/${encodeURIComponent(workflowId)}`
        );

        const container = getElement(
            "workflowDetails",
            "workflow-details",
            "details"
        );

        if (container) {

            container.textContent =
                JSON.stringify(data, null, 2);

        }

        selectedWorkflowId = workflowId;

        console.log(
            "Workflow details loaded:",
            data
        );

        return data;

    } catch (error) {

        console.error(
            "Workflow details error:",
            error
        );

        showMessage(
            error.message,
            "error"
        );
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

        showMessage(
            "Missing workflow ID for approval.",
            "error"
        );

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

        showMessage(
            approved
                ? "Workflow approved successfully."
                : "Workflow rejected successfully.",
            "success"
        );

        await loadWorkflows();

        return data;

    } catch (error) {

        console.error(
            "Approval error:",
            error
        );

        showMessage(
            error.message,
            "error"
        );
    }
}


/* =========================================
   CANCEL WORKFLOW
========================================= */

async function cancelWorkflow(workflowId) {

    if (!workflowId) {

        showMessage(
            "Missing workflow ID for cancellation.",
            "error"
        );

        return;
    }

    if (!confirm(
        "Are you sure you want to cancel this workflow?"
    )) {
        return;
    }

    try {

        const data = await apiRequest(
            `/workflows/${encodeURIComponent(workflowId)}`,
            {
                method: "DELETE"
            }
        );

        showMessage(
            "Workflow cancelled or deleted successfully.",
            "success"
        );

        await loadWorkflows();

        return data;

    } catch (error) {

        console.error(
            "Cancellation error:",
            error
        );

        showMessage(
            error.message,
            "error"
        );
    }
}


/* =========================================
   DASHBOARD INITIALIZATION
========================================= */

function initializeDashboard() {

    console.log(
        "Initializing NEXUS QA dashboard..."
    );

    const form = getElement(
        "runForm",
        "workflowForm",
        "createWorkflowForm"
    );

    if (form && !form.dataset.workflowHandlerAttached) {

        form.addEventListener(
            "submit",
            createWorkflow
        );

        form.dataset.workflowHandlerAttached = "true";
    }

    // Load existing workflows
    loadWorkflows();

    console.log(
        "NEXUS QA dashboard initialized successfully."
    );
}


/* =========================================
   GLOBAL FUNCTION EXPORTS
========================================= */

window.createWorkflow = createWorkflow;
window.loadWorkflows = loadWorkflows;
window.loadWorkflowDetails = loadWorkflowDetails;
window.approveWorkflow = approveWorkflow;
window.cancelWorkflow = cancelWorkflow;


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
