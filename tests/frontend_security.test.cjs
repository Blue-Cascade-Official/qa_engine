const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(
    path.join(__dirname, '..', 'frontend', 'app.js'),
    'utf8',
);

function createContext(options = {}) {
    const elements = new Map();
    const document = {
        getElementById(id) {
            if (!elements.has(id)) {
                elements.set(id, {
                    innerHTML: '',
                    textContent: '',
                    value: '',
                    prepend() {},
                    querySelectorAll: () => [],
                });
            }
            return elements.get(id);
        },
        createElement() {
            return {
                innerHTML: '',
                textContent: '',
                className: '',
            };
        },
        querySelectorAll: () => [],
    };
    const context = vm.createContext({
        document,
        fetch: options.fetch || (() => Promise.reject(new Error('Unexpected fetch'))),
        AbortController: options.AbortController || AbortController,
        TextDecoder,
        TextEncoder,
        setTimeout: options.setTimeout || setTimeout,
        clearTimeout,
        alert() {},
    });

    vm.runInContext(source, context, {filename: 'frontend/app.js'});
    return {context, elements};
}

test('security report renders findings, severity, and scanner statuses', () => {
    const reportFixture = {
        qa: {findings: []},
        security: {
            analysis: {
                summary: 'A confirmed issue was identified.',
                findings: [{
                    severity: 'High',
                    title: 'Unsafe query construction',
                    file: 'database.py',
                    line: 15,
                    evidence: 'User input is interpolated.',
                    impact: 'Unauthorized data access.',
                    recommendation: 'Use parameterized queries.',
                }],
                limitations: ['Semgrep did not complete.'],
            },
            scanner_results: {
                bandit: {
                    status: 'COMPLETED',
                    findings_count: 1,
                    errors: [],
                },
                semgrep: {
                    status: 'FAILED',
                    findings_count: null,
                    errors: ['Scanner failed.'],
                },
                'pip-audit': {
                    status: 'SKIPPED',
                    findings_count: null,
                    errors: ['No dependency manifest was found.'],
                },
            },
        },
    };
    const {context, elements} = createContext();
    context.reportFixture = reportFixture;
    vm.runInContext('renderReport(reportFixture);', context);
    const html = elements.get('security-content').innerHTML;
    for (const expected of [
        'A confirmed issue was identified.',
        'High',
        'Unsafe query construction',
        'COMPLETED',
        '1 scanner alert(s)',
        'FAILED',
        'SKIPPED',
        'No dependency manifest was found.',
        'Assessment limitations',
    ]) {
        assert.ok(
            html.includes(expected),
            `Expected rendered HTML to include: ${expected}`,
        );
    }
});

test('retest report renders verification and generated test statuses', () => {
    const reportFixture = {
        retest: {
            summary: 'A generated regression test did not pass.',
            tests: {
                status: 'FAILED',
                collected: 1,
                passed: 0,
                failed: 1,
                skipped: 0,
                errors: ['Execution finished with a failing assertion.'],
            },
            verified_fixes: [],
            failed_fixes: [],
            unverified_fixes: [{
                finding_id: 'F-001',
                verification_status: 'UNVERIFIED',
                reason: 'The generated test could not verify this fix.',
            }],
            generated_regression_tests: [{
                finding_id: 'F-001',
                status: 'FAILED',
                collected: 1,
                passed: 0,
                failed: 1,
                skipped: 0,
                errors: ['Assertion failed.'],
            }],
        },
    };
    const {context, elements} = createContext();
    context.reportFixture = reportFixture;
    vm.runInContext('renderReport(reportFixture);', context);
    const html = elements.get('retesting-content').innerHTML;

    for (const expected of [
        'A generated regression test did not pass.',
        'Test status:</b> FAILED',
        'Execution finished with a failing assertion.',
        'F-001',
        'UNVERIFIED',
        'Generated regression tests',
        'Assertion failed.',
    ]) {
        assert.ok(
            html.includes(expected),
            `Expected rendered HTML to include: ${expected}`,
        );
    }
});

test('SSE reconnect resumes from the last event without creating workflows', async () => {
    const streamCursors = [];
    let activeStream = false;
    let streamReads = 0;
    const fetch = async (url, options = {}) => {
        if (url.endsWith('/events')) {
            streamCursors.push(options.headers['Last-Event-ID']);
            assert.equal(activeStream, false);
            activeStream = true;
            const requestIndex = streamCursors.length;
            return {
                ok: true,
                body: {
                    getReader() {
                        return {
                            async read() {
                                if (requestIndex === 1 && streamReads++ === 0) {
                                    return {
                                        done: false,
                                        value: new TextEncoder().encode(
                                            'id: 42\n' +
                                            'event: workflow\n' +
                                            'data: {"id":42,"stage":"qa_analysis","message":"done","created_at":"2026-12-02T00:00:00Z"}\n\n',
                                        ),
                                    };
                                }
                                if (requestIndex === 1) {
                                    activeStream = false;
                                    throw new Error('network error');
                                }
                                activeStream = false;
                                return {done: true};
                            },
                        };
                    },
                },
            };
        }

        assert.ok(url.startsWith('/api/workflows/'));
        assert.notEqual(options.method, 'POST');
        return {
            ok: true,
            async json() {
                return {
                    status: 'completed',
                    current_stage: 'final_report',
                    report: null,
                };
            },
        };
    };
    const {context} = createContext({
        fetch,
        setTimeout(callback) {
            queueMicrotask(callback);
            return 1;
        },
    });

    vm.runInContext(
        "currentId = 'workflow-1'; " +
        "globalThis.streamTask = streamWorkflow('workflow-1', new AbortController());",
        context,
    );
    await context.streamTask;

    assert.deepEqual(streamCursors, ['0', '42']);
});

test('duplicate submissions create only one workflow', async () => {
    let resolveStart;
    let startRequests = 0;
    const startResponse = new Promise(resolve => {
        resolveStart = resolve;
    });
    const fetch = (url, options = {}) => {
        if (url === '/api/workflows' && options.method === 'POST') {
            startRequests += 1;
            return startResponse;
        }
        assert.equal(url, '/api/workflows/workflow-1');
        return Promise.resolve({
            ok: true,
            async json() {
                return {
                    status: 'running',
                    current_stage: 'repository',
                    report: null,
                };
            },
        });
    };
    class AbortedController {
        constructor() {
            this.signal = {aborted: true};
        }
        abort() {
            this.signal.aborted = true;
        }
    }
    const {context, elements} = createContext({
        fetch,
        AbortController: AbortedController,
    });
    context.document.getElementById('repo').value =
        'https://github.com/acme/demo';
    const submit = elements.get('repo-form').onsubmit;
    const event = {preventDefault() {}};
    const first = submit(event);
    const duplicate = submit(event);

    assert.equal(startRequests, 1);
    resolveStart({
        ok: true,
        async json() {
            return {workflow_id: 'workflow-1'};
        },
    });
    await Promise.all([first, duplicate]);

    assert.equal(startRequests, 1);
});
