let currentId = null;
let source = null;
let streamTask = null;
let report = null;
let lastEventId = '0';
let startingWorkflow = false;

const $ = id => document.getElementById(id);
const stages = [
    'repository',
    'qa_analysis',
    'fix_planning',
    'approval',
    'building',
    'retesting',
    'security',
    'final_report',
];

function setStage(stage) {
    $('stage').textContent = (stage || '—').replaceAll('_', ' ');
    document.querySelectorAll('.stage').forEach((element, index) => {
        const stageIndex = stages.indexOf(stage);
        element.className = 'stage ' + (
            index < stageIndex
                ? 'done'
                : index === stageIndex
                    ? 'active'
                    : ''
        );
    });
}

function log(event) {
    const element = document.createElement('div');
    element.className = 'log';
    const time = new Date(event.created_at).toLocaleTimeString();
    element.innerHTML =
        `<b>${time}</b> ${escapeHtml(event.message)}`;
    $('logs').prepend(element);
    if (event.stage) {
        setStage(event.stage);
    }
}

function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"]/g, character => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
    })[character]);
}

function apiFetch(url, options = {}) {
    return fetch(url, options);
}

async function responseError(response) {
    const text = await response.text();
    try {
        const body = JSON.parse(text);
        return body.detail || text;
    } catch {
        return text || `Request failed (${response.status}).`;
    }
}

async function refresh() {
    if (!currentId) {
        return;
    }

    const response = await apiFetch(`/api/workflows/${currentId}`);
    if (!response.ok) {
        throw new Error(await responseError(response));
    }

    const workflow = await response.json();
    $('status').textContent = workflow.status;
    $('stage').textContent = workflow.current_stage;
    $('workflow-id').textContent = currentId;
    if (workflow.report) {
        report = workflow.report;
        renderReport(report);
    }
}

function renderReport(value) {
    const findings = value.qa?.findings || [];
    $('finding-count').textContent = findings.length;
    $('findings-content').innerHTML = findings.length
        ? findings.map(finding =>
            `<div class="finding"><span class="sev">` +
            `${escapeHtml(finding.severity)}</span><b> · ` +
            `${escapeHtml(finding.title)}</b><p class="muted">` +
            `${escapeHtml(finding.file || '')} ${finding.line || ''}</p>` +
            `<p>${escapeHtml(finding.evidence || '')}</p></div>`
        ).join('')
        : 'No findings reported.';

    const security = value.security || {};
    const analysis = security.analysis || {};
    const securityFindings = Array.isArray(analysis.findings)
        ? analysis.findings
        : [];
    const scannerResults = security.scanner_results &&
        typeof security.scanner_results === 'object' &&
        !Array.isArray(security.scanner_results)
        ? Object.entries(security.scanner_results)
        : [];
    const findingMarkup = securityFindings.length
        ? securityFindings.map(finding =>
            `<div class="finding"><span class="sev">` +
            `${escapeHtml(finding.severity || 'Unknown')}</span><b> · ` +
            `${escapeHtml(finding.title || 'Untitled finding')}</b>` +
            `<p class="muted">${escapeHtml(finding.file || 'File unavailable')}` +
            `${finding.line ? `:${escapeHtml(finding.line)}` : ''}</p>` +
            `<p>${escapeHtml(finding.evidence || '')}</p>` +
            `<p><b>Impact:</b> ${escapeHtml(finding.impact || '')}</p>` +
            `<p><b>Recommendation:</b> ` +
            `${escapeHtml(finding.recommendation || '')}</p></div>`
        ).join('')
        : `<p class="muted">${analysis.summary
            ? 'No confirmed security findings were reported.'
            : 'Security analysis is not available yet.'}</p>`;
    const scannerMarkup = scannerResults.length
        ? scannerResults.map(([name, result]) => {
            const status = String(result?.status || 'unavailable')
                .toUpperCase();
            const findingCount = Number.isInteger(result?.findings_count)
                ? `${result.findings_count} scanner alert(s)`
                : 'Alert count unavailable';
            const errors = Array.isArray(result?.errors)
                ? result.errors.map(String)
                : result?.errors
                    ? [String(result.errors)]
                    : [];
            const stderr = String(result?.stderr || '').trim();
            if (status !== 'COMPLETED' && stderr) {
                errors.push(stderr.slice(0, 500));
            }
            const detailMarkup = errors.length
                ? `<p class="muted">${errors.map(escapeHtml).join('<br>')}</p>`
                : '';
            return `<div class="finding"><b>${escapeHtml(name)}</b> · ` +
                `<span class="sev">${escapeHtml(status)}</span>` +
                `<p class="muted">${escapeHtml(findingCount)}</p>` +
                detailMarkup + '</div>';
        }).join('')
        : '<p class="muted">Scanner results are pending.</p>';
    const summaryMarkup = analysis.summary
        ? `<p>${escapeHtml(analysis.summary)}</p>`
        : '';
    const limitations = Array.isArray(analysis.limitations)
        ? analysis.limitations
        : [];
    const limitationsMarkup = limitations.length
        ? `<details><summary>Assessment limitations</summary><ul>` +
            `${limitations.map(item => `<li>${escapeHtml(item)}</li>`).join('')}` +
            '</ul></details>'
        : '';
    $('security-content').innerHTML =
        summaryMarkup +
        '<h4>Confirmed findings</h4>' + findingMarkup +
        '<h4>Scanner results</h4>' + scannerMarkup +
        limitationsMarkup;

    const retest = value.retest || {};
    const tests = retest.tests || {};
    const testStatus = String(tests.status || 'NOT_RUN').toUpperCase();
    const testCounts = [
        `collected: ${Number.isInteger(tests.collected) ? tests.collected : '—'}`,
        `passed: ${Number.isInteger(tests.passed) ? tests.passed : '—'}`,
        `failed: ${Number.isInteger(tests.failed) ? tests.failed : '—'}`,
        `skipped: ${Number.isInteger(tests.skipped) ? tests.skipped : '—'}`,
    ].join(' · ');
    const testErrors = Array.isArray(tests.errors) ? tests.errors : [];
    const testErrorsMarkup = testErrors.length
        ? `<p class="muted">${testErrors.map(escapeHtml).join('<br>')}</p>`
        : '';
    const verificationGroups = [
        ['VERIFIED', retest.verified_fixes],
        ['FAILED', retest.failed_fixes],
        ['UNVERIFIED', retest.unverified_fixes],
    ];
    const verificationMarkup = verificationGroups.flatMap(([status, items]) =>
        (Array.isArray(items) ? items : []).map(item =>
            `<div class="finding"><b>${escapeHtml(item.finding_id || 'Finding')}</b>` +
            ` · <span class="sev">${status}</span>` +
            `<p>${escapeHtml(item.reason || item.evidence || item.test_result || '')}</p></div>`
        )
    ).join('');
    const generatedTests = Array.isArray(retest.generated_regression_tests)
        ? retest.generated_regression_tests
        : [];
    const generatedTestMarkup = generatedTests.length
        ? '<h4>Generated regression tests</h4>' +
            generatedTests.map(item => {
                const errors = Array.isArray(item.errors)
                    ? item.errors
                    : [];
                return `<div class="finding"><b>${escapeHtml(item.finding_id || 'Finding')}</b>` +
                    ` · <span class="sev">${escapeHtml(item.status || 'NOT_RUN')}</span>` +
                    `<p class="muted">collected: ${Number.isInteger(item.collected) ? item.collected : '—'}` +
                    ` · passed: ${Number.isInteger(item.passed) ? item.passed : '—'}` +
                    ` · failed: ${Number.isInteger(item.failed) ? item.failed : '—'}` +
                    ` · skipped: ${Number.isInteger(item.skipped) ? item.skipped : '—'}</p>` +
                    (errors.length
                        ? `<p class="muted">${errors.map(escapeHtml).join('<br>')}</p>`
                        : '') +
                    '</div>';
            }).join('')
        : '';
    const retestSummary = retest.summary
        ? `<p>${escapeHtml(retest.summary)}</p>`
        : '';
    $('retesting-content').innerHTML =
        retestSummary +
        `<p><b>Test status:</b> ${escapeHtml(testStatus)} · ${testCounts}</p>` +
        testErrorsMarkup +
        (verificationMarkup || '<p class="muted">No fix verification results.</p>') +
        generatedTestMarkup;

    $('diffs').textContent = (value.changes || [])
        .map(change => change.diff)
        .join('\n') || 'No applied code changes.';

    $('downloads').innerHTML =
        '<button type="button" data-format="json">JSON ↓</button>' +
        '<button type="button" data-format="html">HTML ↓</button>';
    $('downloads').querySelectorAll('button').forEach(button => {
        button.onclick = () => downloadReport(button.dataset.format);
    });

    renderApprovals(value.fixes || []);
}

async function downloadReport(format) {
    try {
        const response = await apiFetch(
            `/api/workflows/${currentId}/report?format=${format}`
        );
        if (!response.ok) {
            throw new Error(await responseError(response));
        }

        const objectUrl = URL.createObjectURL(await response.blob());
        const link = document.createElement('a');
        link.href = objectUrl;
        link.download = `qa-engine-report.${format}`;
        link.click();
        setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
    } catch (error) {
        alert(error.message);
    }
}

function renderApprovals(fixes) {
    const target = $('approvals');
    if (!fixes.length) {
        target.innerHTML =
            '<p class="muted">No fixes awaiting approval.</p>';
        return;
    }

    target.innerHTML = fixes.map(fix =>
        `<div class="fix"><h4>${escapeHtml(fix.title || fix.id)}</h4>` +
        `<p>${escapeHtml(fix.explanation || '')} · Risk: ` +
        `${escapeHtml(fix.risk || 'unspecified')}</p><pre class="diff">` +
        `${(fix.files || []).map(file =>
            escapeHtml(file.diff)
        ).join('\n')}</pre><label><input type="checkbox" ` +
        `id="decision-${escapeHtml(fix.id)}"> Approve this fix</label></div>`
    ).join('') +
        '<button id="save-approval">Save decisions & resume</button>';

    $('save-approval').onclick = async () => {
        try {
            const decisions = fixes.map(fix => ({
                fix_id: fix.id,
                approved: $(`decision-${fix.id}`).checked,
            }));
            const approvalResponse = await apiFetch(
                `/api/workflows/${currentId}/approvals`,
                {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({decisions}),
                }
            );
            if (!approvalResponse.ok) {
                throw new Error(await responseError(approvalResponse));
            }

            const resumeResponse = await apiFetch(
                `/api/workflows/${currentId}/resume`,
                {method: 'POST'}
            );
            if (!resumeResponse.ok) {
                throw new Error(await responseError(resumeResponse));
            }
            $('approvals').innerHTML =
                '<p class="muted">Workflow resumed.</p>';
        } catch (error) {
            alert(error.message);
        }
    };
}

function processEventBlock(block, workflowId) {
    if (workflowId !== currentId) {
        return;
    }

    const id = block.split('\n')
        .find(line => line.startsWith('id:'));
    if (id) {
        lastEventId = id.slice(3).trim();
    }

    const data = block.split('\n')
        .filter(line => line.startsWith('data:'))
        .map(line => line.slice(5).trimStart())
        .join('\n');
    if (!data) {
        return;
    }

    const event = JSON.parse(data);
    log(event);
    if (event.payload?.fixes) {
        report = report || {};
        report.fixes = event.payload.fixes;
        renderApprovals(report.fixes);
    }
    refresh().catch(error => alert(error.message));
}

function waitForRetry(delay, signal) {
    return new Promise(resolve => {
        if (signal.aborted) {
            resolve();
            return;
        }

        const timeout = setTimeout(() => {
            signal.removeEventListener('abort', abort);
            resolve();
        }, delay);
        const abort = () => {
            clearTimeout(timeout);
            resolve();
        };
        signal.addEventListener('abort', abort, {once: true});
    });
}

async function streamWorkflow(workflowId, controller) {
    let retryDelay = 1000;
    let disconnected = false;

    while (!controller.signal.aborted) {
        try {
            const response = await apiFetch(
                `/api/workflows/${workflowId}/events`,
                {
                    headers: {
                        'Accept': 'text/event-stream',
                        'Last-Event-ID': lastEventId,
                    },
                    signal: controller.signal,
                }
            );
            if (!response.ok) {
                throw new Error(await responseError(response));
            }
            if (!response.body) {
                throw new Error('The event stream is unavailable.');
            }

            if (disconnected) {
                log({
                    created_at: new Date().toISOString(),
                    message: 'Event stream reconnected.',
                });
                disconnected = false;
            }
            retryDelay = 1000;

            const reader = response.body.getReader();
            const decoder = new TextDecoder();
            let buffer = '';
            while (!controller.signal.aborted) {
                const {done, value} = await reader.read();
                if (done) {
                    break;
                }
                buffer += decoder.decode(value, {stream: true});
                buffer = buffer.replace(/\r\n/g, '\n');
                const blocks = buffer.split('\n\n');
                buffer = blocks.pop();
                blocks.forEach(block => processEventBlock(block, workflowId));
            }
            if (buffer.trim()) {
                processEventBlock(buffer, workflowId);
            }

            await refresh();
            if (['completed', 'failed'].includes($('status').textContent)) {
                return;
            }
            await waitForRetry(750, controller.signal);
        } catch (error) {
            if (controller.signal.aborted) {
                return;
            }
            if (!disconnected) {
                log({
                    created_at: new Date().toISOString(),
                    message: `Event stream disconnected; reconnecting: ${error.message}`,
                });
                disconnected = true;
            }
            await waitForRetry(retryDelay, controller.signal);
            retryDelay = Math.min(retryDelay * 2, 15000);
        }
    }
}

$('repo-form').onsubmit = async event => {
    event.preventDefault();
    if (startingWorkflow) {
        return;
    }
    startingWorkflow = true;
    $('logs').innerHTML = '';
    $('approvals').innerHTML = '';
    $('status').textContent = 'Starting';

    try {
        const response = await apiFetch('/api/workflows', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                repository_url: $('repo').value,
            }),
        });
        if (!response.ok) {
            throw new Error(await responseError(response));
        }

        const body = await response.json();
        currentId = body.workflow_id;
        lastEventId = '0';
        $('workflow-id').textContent = currentId;
        if (source) {
            source.abort();
            if (streamTask) {
                await streamTask;
            }
        }
        source = new AbortController();
        streamTask = streamWorkflow(currentId, source);
        await refresh();
    } catch (error) {
        alert(error.message);
    } finally {
        startingWorkflow = false;
    }
};
