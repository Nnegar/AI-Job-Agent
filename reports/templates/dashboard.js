
        // Pipeline Table State
        let filteredPipelineJobs = [...ALL_PIPELINE_JOBS];
        let pipeCurrentPage = 1;
        let pipePageSize = 25;
        let activeStageFilter = 'all_active';

        // DB Table State
        let filteredDbJobs = [...ALL_DB_JOBS];
        let dbCurrentPage = 1;
        let dbPageSize = 25;

        // Current Active Modal Job
        let currentModalJobId = null;

        // Navigation Tabs
        function switchNavTab(tabName) {
            localStorage.setItem('active_nav_tab', tabName);
            document.querySelectorAll('.nav-tab-btn').forEach(b => b.classList.remove('active'));
            document.querySelectorAll('.tab-content').forEach(c => c.style.display = 'none');

            const btn = document.getElementById('tab-btn-' + tabName);
            const content = document.getElementById('tab-' + tabName);
            if (btn) btn.classList.add('active');
            if (content) content.style.display = 'block';

            if (tabName === 'applications') {
                loadActionQueue();
            } else if (tabName === 'pipeline') {
                renderPipelineTable();
            } else if (tabName === 'database') {
                renderDatabaseTable();
            } else if (tabName === 'companies') {
                loadCompanies();
            }
        }

        function renderActionCard(j) {
            const jid = j.id;
            const priority = (j.priority || 'medium').toLowerCase();
            const priorityClass = priority === 'high' ? 'priority-high' : 'priority-medium';
            const cvName = j.recommended_cv || 'General_Technical_CV';
            const letterText = j.letter_text ? escapeHtml(j.letter_text) : 'No cover letter generated yet (Cover letter is optional).';
            const url = j.url || '#';
            const fresh = j.freshness || { badge: '🟢 Recent', class: 'fresh-recent' };

            let strengthsItems = '';
            if (j.strengths_list && j.strengths_list.length > 0) {
                strengthsItems = j.strengths_list.slice(0, 3).map(s => `<li>${escapeHtml(s)}</li>`).join('');
            } else {
                strengthsItems = '<li>Matches core technical background</li>';
            }

            let gapsRendered = '';
            if (j.skill_gaps_classified && j.skill_gaps_classified.length > 0) {
                gapsRendered = j.skill_gaps_classified.slice(0, 3).map(g => `
                    <li class="gap-item">
                        <span class="gap-pill ${g.badge_class || 'gap-pill-mid'}">${escapeHtml(g.tier || 'Address in Interview')}</span>
                        <strong class="gap-name">${escapeHtml(g.skill || '')}</strong>: ${escapeHtml(g.description || '')}
                    </li>
                `).join('');
            } else {
                gapsRendered = '<li>No critical blockers identified</li>';
            }

            const locStr = String(j.location || '');
            const mprio = j.market_priority || {};
            const isNl = mprio.is_primary || locStr.toLowerCase().includes('netherlands') || locStr.toLowerCase().includes('amsterdam') || locStr.toLowerCase().includes('rotterdam') || locStr.toLowerCase().includes('utrecht') || locStr.toLowerCase().includes('eindhoven');
            const marketBadge = isNl ? '<span class="badge badge-market-primary">🇳🇱 PRIMARY MARKET</span>' : '';

            const score = parseFloat(j.final_score || j.match_score || 85.0).toFixed(1);

            return `
            <div class="job-card" id="card-${jid}" data-priority="${priority}" data-track="${escapeHtml(j.primary_track || '')}" data-company="${escapeHtml((j.company || '').toLowerCase())}" data-title="${escapeHtml((j.title || '').toLowerCase())}" data-location="${escapeHtml(locStr.toLowerCase())}" data-is-nl="${isNl ? 'true' : 'false'}">
                <div class="card-header">
                    <div class="card-title-group">
                        <div class="company-badge-row">
                            <span class="company-badge">${escapeHtml(j.company || '')}</span>
                            <span class="freshness-badge ${fresh.class || 'fresh-recent'}">${fresh.badge || '🟢 Recent'}</span>
                        </div>
                        <h3 class="job-title">${escapeHtml(j.title || '')}</h3>
                        <div class="job-location">📍 ${escapeHtml(j.location || 'Europe / Hybrid')}</div>
                    </div>
                    <div class="card-badges">
                        ${marketBadge}
                        <span class="badge ${priorityClass}">${priority.toUpperCase()} PRIORITY</span>
                        <span class="score-badge">${score}% Match</span>
                        <span class="badge badge-prepared">PREPARED</span>
                    </div>
                </div>

                <div class="card-meta-bar">
                    <div class="meta-item"><strong>Track:</strong> <span class="track-tag">${escapeHtml(j.primary_track || 'general')}</span></div>
                    <div class="meta-item"><strong>CV Package:</strong> <span class="cv-tag">📄 ${escapeHtml(cvName)}</span></div>
                    <div class="meta-item-actions">
                        <a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" class="btn btn-apply-link">Apply on Company Site ↗</a>
                        <button class="btn btn-applied" id="btn-applied-${jid}" onclick="markAsApplied(${jid}, ${escapeHtml(JSON.stringify(j.company || ''))}, ${escapeHtml(JSON.stringify(j.title || ''))})">
                            ✓ Mark as Applied
                        </button>
                        <button class="btn btn-delete-action" id="btn-delete-${jid}" onclick="promptDeleteJob(${jid})" title="Delete this job from the database">
                            🗑️ Delete
                        </button>
                    </div>
                </div>

                <div class="card-insights">
                    <div class="insight-col">
                        <div class="insight-title">✓ Matching Strengths</div>
                        <ul class="insight-list strengths-list">
                            ${strengthsItems}
                        </ul>
                    </div>
                    <div class="insight-col">
                        <div class="insight-title">⚠️ Prep Points / Skill Gaps (3-Tier Classification)</div>
                        <ul class="insight-list gaps-list">
                            ${gapsRendered}
                        </ul>
                    </div>
                </div>

                <div class="accordion-section">
                    <div class="accordion-header" onclick="toggleAccordion('letter-${jid}')">
                        <span>✉ Tailored Cover Letter Package</span>
                        <span class="accordion-icon" id="icon-letter-${jid}">▼</span>
                    </div>
                    <div class="accordion-body" id="letter-${jid}">
                        <div class="letter-actions-bar">
                            <span class="letter-status">Status: <strong>${escapeHtml(j.review_status || (j.letter_text ? 'draft' : 'optional'))}</strong></span>
                            ${j.letter_text ? `<button class="btn btn-copy" onclick="copyLetter(${jid})">📋 Copy Letter to Clipboard</button>` : ''}
                        </div>
                        <textarea class="letter-textarea" id="textarea-letter-${jid}" readonly>${letterText}</textarea>
                    </div>
                </div>
            </div>
            `;
        }

        async function loadActionQueue() {
            try {
                const resp = await fetch('/api/action-queue');
                if (!resp.ok) return;
                const data = await resp.json();
                const container = document.getElementById('action-jobs-container');
                if (!container) return;

                const total = data.total !== undefined ? data.total : (data.jobs ? data.jobs.length : 0);
                const high = data.high !== undefined ? data.high : 0;
                const med = data.medium !== undefined ? data.medium : 0;

                const aqBadge = document.getElementById('badge-applications-count');
                if (aqBadge) aqBadge.innerText = total;
                const topAq = document.getElementById('top-action-count');
                if (topAq) topAq.innerText = total;
                const topSub = document.getElementById('top-action-sub');
                if (topSub) topSub.innerText = `${high} High Priority • ${med} Medium`;
                const pill = document.getElementById('action-queue-summary-pill');
                if (pill) pill.innerText = `${total} Prepared • ${high} High Priority • ${med} Medium`;
                const cntAll = document.getElementById('cnt-filter-all');
                if (cntAll) cntAll.innerText = total;
                const cntHigh = document.getElementById('cnt-filter-high');
                if (cntHigh) cntHigh.innerText = high;
                const cntMed = document.getElementById('cnt-filter-med');
                if (cntMed) cntMed.innerText = med;

                if (!data.jobs || data.jobs.length === 0) {
                    container.innerHTML = `
                        <div class="empty-state" style="text-align:center; padding:48px 24px; color:var(--text-secondary); background:rgba(255,255,255,0.02); border-radius:12px; border:1px dashed var(--border-color); max-width:640px; margin:32px auto;">
                            <div style="font-size:36px; margin-bottom:12px;">📋</div>
                            <h3 style="color:var(--text-primary); font-size:16px; font-weight:600; margin-bottom:8px;">No Pending Applications in Action Queue</h3>
                            <p style="font-size:13px; color:var(--text-secondary); line-height:1.6; margin-bottom:18px;">
                                The <strong>Action Queue</strong> displays vacancies that have passed Stage 3 automated shortlisting or manual approval ready for immediate submission.<br><br>
                                All ingested vacancies, including newly discovered opportunities and roles awaiting manual review or verification, are stored in the <strong>Job Database Archive</strong>.
                            </p>
                            <button class="btn btn-primary" onclick="switchNavTab('database')" style="display:inline-flex; align-items:center; gap:8px; margin:0 auto; padding:8px 18px; font-size:13px;">
                                <span>Explore Job Database Archive ➔</span>
                            </button>
                        </div>
                    `;
                    return;
                }

                let htmlCards = '';
                data.jobs.forEach(j => {
                    htmlCards += renderActionCard(j);
                });
                container.innerHTML = htmlCards;

                document.querySelectorAll('#action-jobs-container .job-card').forEach(card => {
                    const jid = card.id.replace('card-', '');
                    if (localStorage.getItem(`app_status_${jid}`) === 'applied') {
                        card.style.display = 'none';
                    }
                });
            } catch (err) {
                console.error('Failed to load action queue:', err);
            }
        }

        async function approveNeedsReviewJob(jobId, company, title) {
            const btn = document.getElementById('btn-approve-' + jobId);
            const card = document.getElementById('card-review-' + jobId);
            if (btn) {
                btn.disabled = true;
                btn.innerText = 'Approving...';
            }

            try {
                const resp = await fetch(`/api/jobs/${jobId}/approve-to-action-plan`, {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'}
                });
                const res = await resp.json();
                if (resp.ok && res.success) {
                    showToast(`✓ ${company}: ${title} approved and moved to Action Plan!`);
                    if (card) {
                        card.style.transition = 'all 0.35s ease';
                        card.style.opacity = '0';
                        card.style.transform = 'translateY(-10px)';
                        setTimeout(() => {
                            card.remove();
                            updateReviewBadgeAfterAction();
                            loadActionQueue();
                        }, 350);
                    } else {
                        updateReviewBadgeAfterAction();
                        loadActionQueue();
                    }
                } else {
                    showToast(`Error: ${res.error || 'Failed to approve job'}`, 'error');
                    if (btn) {
                        btn.disabled = false;
                        btn.innerText = '✓ Approve & Send to Action Plan';
                    }
                }
            } catch (err) {
                showToast(`Network error: ${err.message}`, 'error');
                if (btn) {
                    btn.disabled = false;
                    btn.innerText = '✓ Approve & Send to Action Plan';
                }
            }
        }

        async function rejectNeedsReviewJob(jobId, company, title) {
            if (!confirm(`Are you sure you want to reject "${title}" at ${company}?`)) {
                return;
            }
            const btn = document.getElementById('btn-reject-' + jobId);
            const card = document.getElementById('card-review-' + jobId);
            if (btn) {
                btn.disabled = true;
                btn.innerText = 'Rejecting...';
            }

            try {
                const resp = await fetch(`/api/jobs/${jobId}/reject-from-review`, {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({reason: 'Rejected by user from Needs Review tab'})
                });
                const res = await resp.json();
                if (resp.ok && res.success) {
                    showToast(`✕ ${company}: ${title} rejected.`);
                    if (card) {
                        card.style.transition = 'all 0.35s ease';
                        card.style.opacity = '0';
                        card.style.transform = 'translateY(-10px)';
                        setTimeout(() => {
                            card.remove();
                            updateReviewBadgeAfterAction();
                            loadActionQueue();
                        }, 350);
                    } else {
                        updateReviewBadgeAfterAction();
                        loadActionQueue();
                    }
                } else {
                    showToast(`Error: ${res.error || 'Failed to reject job'}`, 'error');
                    if (btn) {
                        btn.disabled = false;
                        btn.innerText = '✕ Reject';
                    }
                }
            } catch (err) {
                showToast(`Network error: ${err.message}`, 'error');
                if (btn) {
                    btn.disabled = false;
                    btn.innerText = '✕ Reject';
                }
            }
        }

        function updateReviewBadgeAfterAction() {
            const container = document.getElementById('needs-review-jobs-container');
            if (!container) return;
            const cards = container.querySelectorAll('.job-card');
            let total = 0, sv = 0, mc = 0, lr = 0;
            cards.forEach(c => {
                total++;
                const q = c.getAttribute('data-queue');
                if (q === 'needs_source_verification') sv++;
                else if (q === 'language_review') lr++;
                else if (q === 'manual_candidate_check') mc++;
            });
            const badge = document.getElementById('badge-needs-review-count');
            if (badge) badge.innerText = total;
            const pill = document.getElementById('review-count-pill');
            if (pill) pill.innerText = `${total} Awaiting Review`;
            const cntAll = document.getElementById('cnt-review-all');
            if (cntAll) cntAll.innerText = total;
            const cntSv = document.getElementById('cnt-review-source');
            if (cntSv) cntSv.innerText = sv;
            const cntMc = document.getElementById('cnt-review-manual');
            if (cntMc) cntMc.innerText = mc;
            const cntLr = document.getElementById('cnt-review-lang');
            if (cntLr) cntLr.innerText = lr;
            const hdrSv = document.getElementById('hdr-cnt-source');
            if (hdrSv) hdrSv.innerText = sv;
            const hdrMc = document.getElementById('hdr-cnt-manual');
            if (hdrMc) hdrMc.innerText = mc;
            const hdrLr = document.getElementById('hdr-cnt-lang');
            if (hdrLr) hdrLr.innerText = lr;

            if (total === 0) {
                container.innerHTML = `
                    <div class="empty-state" style="text-align:center; padding:48px 24px; color:var(--text-secondary); background:rgba(255,255,255,0.02); border-radius:12px; border:1px dashed var(--border-color); max-width:640px; margin:32px auto;">
                        <div style="font-size:36px; margin-bottom:12px;">✅</div>
                        <h3 style="color:var(--text-primary); font-size:16px; font-weight:600; margin-bottom:8px;">Needs Review Queue is Empty</h3>
                        <p style="font-size:13px; color:var(--text-secondary); line-height:1.6; margin-bottom:18px;">
                            All newly ingested opportunities have either been processed directly into the Action Queue or safely archived in the database.
                        </p>
                    </div>
                `;
            }
        }

        function filterReviewQueue(queue, btnEl) {
            document.querySelectorAll('#tab-needs_review .filter-btn-group .filter-btn').forEach(b => b.classList.remove('active'));
            if (btnEl) btnEl.classList.add('active');
            const container = document.getElementById('needs-review-jobs-container');
            if (!container) return;
            const cards = container.querySelectorAll('.job-card');
            cards.forEach(c => {
                const q = c.getAttribute('data-queue');
                if (queue === 'all' || q === queue) {
                    c.style.display = 'block';
                } else {
                    c.style.display = 'none';
                }
            });
        }

        function filterReviewJobs(track, btnEl) {
            document.querySelectorAll('#tab-needs_review .filter-btn').forEach(b => b.classList.remove('active'));
            if (btnEl) btnEl.classList.add('active');
            const container = document.getElementById('needs-review-jobs-container');
            if (!container) return;
            const cards = container.querySelectorAll('.job-card');
            cards.forEach(c => {
                if (track === 'all' || c.getAttribute('data-track') === track) {
                    c.style.display = 'block';
                } else {
                    c.style.display = 'none';
                }
            });
        }

        function handleReviewSearch() {
            const query = (document.getElementById('review-search-input')?.value || '').toLowerCase().trim();
            const container = document.getElementById('needs-review-jobs-container');
            if (!container) return;
            const cards = container.querySelectorAll('.job-card');
            cards.forEach(c => {
                const comp = c.getAttribute('data-company') || '';
                const title = c.getAttribute('data-title') || '';
                const loc = c.getAttribute('data-location') || '';
                if (!query || comp.includes(query) || title.includes(query) || loc.includes(query)) {
                    c.style.display = 'block';
                } else {
                    c.style.display = 'none';
                }
            });
        }

        // Accordion Toggle
        function toggleAccordion(id) {
            const body = document.getElementById(id);
            const icon = document.getElementById('icon-' + id);
            if (body.classList.contains('open')) {
                body.classList.remove('open');
                if (icon) icon.innerText = '▼';
            } else {
                body.classList.add('open');
                if (icon) icon.innerText = '▲';
            }
        }

        // Copy Cover Letter
        function copyLetter(jobId) {
            const textarea = document.getElementById('textarea-letter-' + jobId);
            if (textarea) {
                textarea.select();
                navigator.clipboard.writeText(textarea.value);
                showToast('✓ Tailored cover letter copied to clipboard!');
            }
        }

        function updateJobStatus(jobId, newStatus) {
            if (newStatus === 'applied') {
                return markAsApplied(jobId, '', '');
            }
            return changePipelineStage(jobId, newStatus);
        }

        // Action Queue: Mark as Applied
        async function markAsApplied(jobId, company, title) {
            const card = document.getElementById('card-' + jobId);
            const btn = document.getElementById('btn-applied-' + jobId);
            if (btn) {
                btn.disabled = true;
                btn.innerText = 'Applying...';
            }

            // Determine priority of the job being applied
            let jobPriority = 'high';
            const dbJobRef = ALL_DB_JOBS.find(j => j.id === jobId);
            if (dbJobRef && dbJobRef.priority) {
                jobPriority = (dbJobRef.priority || '').toLowerCase();
            } else if (card) {
                if (card.querySelector('.badge-priority.priority-medium')) {
                    jobPriority = 'medium';
                }
            }

            // Animate card removal from Tab 1
            if (card) {
                card.classList.add('vanishing');
                setTimeout(() => {
                    if (card.parentNode) card.parentNode.removeChild(card);
                    decrementActionQueueCount(jobPriority);
                }, 350);
            } else {
                decrementActionQueueCount(jobPriority);
            }

            const todayStr = new Date().toISOString().split('T')[0];

            // Add to pipeline data locally
            const existingPipeIndex = ALL_PIPELINE_JOBS.findIndex(j => j.id === jobId);
            if (existingPipeIndex >= 0) {
                ALL_PIPELINE_JOBS[existingPipeIndex].stage = 'applied';
                ALL_PIPELINE_JOBS[existingPipeIndex].applied_date = todayStr;
            } else {
                // Find in DB
                const dbJob = ALL_DB_JOBS.find(j => j.id === jobId) || {};
                ALL_PIPELINE_JOBS.unshift({
                    id: jobId,
                    company: company || dbJob.company || 'Company',
                    title: title || dbJob.title || 'Role',
                    location: dbJob.location || 'Europe',
                    track: dbJob.track || 'telecom_ai',
                    priority: dbJob.priority || jobPriority,
                    score: dbJob.score || 85.0,
                    stage: 'applied',
                    applied_date: todayStr,
                    url: dbJob.url || '#',
                    cv: 'General_CV',
                    letter: '',
                    notes: '',
                });
            }

            // Update in DB records
            if (dbJobRef) dbJobRef.status = 'applied';

            updateStageCountersLocally();

            try {
                const res = await fetch(`/api/applications/${jobId}/status`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ status: 'applied', applied_date: todayStr })
                });

                if (res.ok) {
                    const data = await res.json();
                    showToast(`✓ Job #${jobId} (${company}) marked as APPLIED and entered Pipeline!`);
                    updateStageCountersFromSummary(data.summary);
                } else {
                    throw new Error('API server not running');
                }
            } catch (err) {
                localStorage.setItem(`app_status_${jobId}`, 'applied');
                showToast(`✓ Job #${jobId} (${company}) marked as APPLIED (Saved locally)!`);
                updateStageCountersLocally();
            }

            filterPipelineTable();
            renderDatabaseTable();
        }

        function decrementActionQueueCount(priority) {
            const topEl = document.getElementById('top-action-count');
            const subEl = document.getElementById('top-action-sub');
            const badgeEl = document.getElementById('badge-applications-count');
            const pillEl = document.getElementById('action-queue-summary-pill');
            const cntAll = document.getElementById('cnt-filter-all');
            const cntHigh = document.getElementById('cnt-filter-high');
            const cntMed = document.getElementById('cnt-filter-med');

            const curTotal = topEl ? Math.max(0, parseInt(topEl.innerText, 10) - 1) : 0;
            let curHigh = cntHigh ? parseInt(cntHigh.innerText, 10) : 0;
            let curMed = cntMed ? parseInt(cntMed.innerText, 10) : 0;

            if (priority === 'high') {
                curHigh = Math.max(0, curHigh - 1);
            } else if (priority === 'medium') {
                curMed = Math.max(0, curMed - 1);
            }

            if (topEl) topEl.innerText = curTotal;
            if (badgeEl) badgeEl.innerText = curTotal;
            if (subEl) subEl.innerText = `${curHigh} High Priority • ${curMed} Medium`;
            if (pillEl) pillEl.innerText = `${curTotal} Prepared • ${curHigh} High Priority • ${curMed} Medium`;
            if (cntAll) cntAll.innerText = curTotal;
            if (cntHigh) cntHigh.innerText = curHigh;
            if (cntMed) cntMed.innerText = curMed;
        }

        // ========================================================
        // PIPELINE TABLE, STAGE FILTERS & PAGINATION
        // ========================================================
        function filterPipelineStage(stageKey, el) {
            document.querySelectorAll('.stage-box').forEach(b => b.classList.remove('active'));
            if (el) el.classList.add('active');

            activeStageFilter = stageKey;
            const selectEl = document.getElementById('pipe-filter-stage');
            if (selectEl) selectEl.value = stageKey;

            filterPipelineTable();
        }

        function filterPipelineTable() {
            const search = (document.getElementById('pipe-search').value || '').toLowerCase().trim();
            const stage = (document.getElementById('pipe-filter-stage').value || activeStageFilter).toLowerCase();
            const company = (document.getElementById('pipe-filter-company').value || 'all').toLowerCase();
            const track = (document.getElementById('pipe-filter-track').value || 'all').toLowerCase();
            const priority = (document.getElementById('pipe-filter-priority').value || 'all').toLowerCase();

            filteredPipelineJobs = ALL_PIPELINE_JOBS.filter(j => {
                if (search) {
                    const fullText = (j.company + ' ' + j.title + ' ' + j.location + ' ' + j.track).toLowerCase();
                    if (!fullText.includes(search)) return false;
                }
                if (stage === 'all_active') {
                    if (['rejected', 'withdrawn'].includes(j.stage)) return false;
                } else if (stage !== 'all') {
                    if (j.stage !== stage) return false;
                }
                if (company !== 'all' && j.company.toLowerCase() !== company) return false;
                if (track !== 'all' && (j.track || '').toLowerCase() !== track) return false;
                if (priority !== 'all' && (j.priority || '').toLowerCase() !== priority) return false;
                return true;
            });

            pipeCurrentPage = 1;
            renderPipelineTable();
        }

        function renderPipelineTable() {
            const tbody = document.getElementById('pipe-table-body');
            const info = document.getElementById('pipe-pagination-info');
            const controls = document.getElementById('pipe-pagination-controls');
            if (!tbody) return;

            const total = filteredPipelineJobs.length;
            const totalPages = Math.max(1, Math.ceil(total / pipePageSize));
            const startIdx = (pipeCurrentPage - 1) * pipePageSize;
            const endIdx = Math.min(startIdx + pipePageSize, total);
            const pageItems = filteredPipelineJobs.slice(startIdx, endIdx);

            info.innerText = `Showing ${total === 0 ? 0 : startIdx + 1}–${endIdx} of ${total} applications`;

            let rowsHtml = '';
            for (const j of pageItems) {
                const isManual = j.origin === 'manual_entry' || j.score === null || j.score === undefined || isNaN(parseFloat(j.score));
                let prioBadge = '';
                let scoreBadge = '';
                if (isManual) {
                    prioBadge = '<span class="badge" style="background:rgba(255,255,255,0.08); color:var(--text-muted); font-size:10px;">MANUAL</span>';
                    scoreBadge = '<span class="score-pill" style="opacity:0.6;">—</span>';
                } else {
                    const prioClass = j.priority === 'high' ? 'priority-high' : (j.priority === 'medium' ? 'priority-medium' : '');
                    const prioLabel = (j.priority || 'medium').toUpperCase();
                    prioBadge = `<span class="badge ${prioClass}" style="font-size:10px;">${prioLabel}</span>`;
                    scoreBadge = `<span class="score-pill">${parseFloat(j.score).toFixed(1)}%</span>`;
                }
                const appliedDateStr = j.applied_date ? j.applied_date.replace(/T.*/, '') : 'Recently';

                // Next Action button
                let nextBtnHtml = '';
                if (j.stage === 'applied') {
                    nextBtnHtml = `<button class="btn btn-primary-sm" onclick="advanceStageDirect(${j.id}, 'screening')">➔ Move to Screening</button>`;
                } else if (j.stage === 'screening') {
                    nextBtnHtml = `<button class="btn btn-primary-sm" onclick="advanceStageDirect(${j.id}, 'interview')">➔ Move to Interview</button>`;
                } else if (j.stage === 'interview' || j.stage === 'interviewing') {
                    nextBtnHtml = `<button class="btn btn-success-sm" onclick="advanceStageDirect(${j.id}, 'offered')">🎉 Offer Received</button>`;
                } else if (j.stage === 'offered') {
                    nextBtnHtml = `<span style="color:var(--accent-green); font-size:12px; font-weight:700;">🏆 Offer Received</span>`;
                } else {
                    nextBtnHtml = `<span style="color:var(--text-muted); font-size:12px;">—</span>`;
                }

                rowsHtml += `
                <tr id="pipe-row-${j.id}">
                    <td><strong>#${j.id}</strong></td>
                    <td><strong>${escapeHtml(j.company)}</strong></td>
                    <td><a href="${escapeHtml(j.url)}" target="_blank" rel="noopener noreferrer" style="color:var(--text-primary); text-decoration:none; font-weight:600;">${escapeHtml(j.title)}</a></td>
                    <td><span style="color:var(--text-secondary);">${escapeHtml(j.location)}</span></td>
                    <td><span class="track-tag" style="font-size:11px;">${escapeHtml(j.track)}</span></td>
                    <td>${scoreBadge}</td>
                    <td>${prioBadge}</td>
                    <td>
                        <span class="stage-pill stage-${j.stage}" id="pipe-stage-pill-${j.id}">${j.stage.toUpperCase()}</span>
                    </td>
                    <td><span style="color:var(--text-secondary); font-size:12px;">${appliedDateStr}</span></td>
                    <td>
                        <div class="pipe-table-actions">
                            ${nextBtnHtml}
                            <select class="stage-dropdown-mini" onchange="changePipelineStage(${j.id}, this.value)">
                                <option value="applied" ${j.stage === 'applied' ? 'selected' : ''}>Applied</option>
                                <option value="screening" ${j.stage === 'screening' ? 'selected' : ''}>Screening</option>
                                <option value="interview" ${['interview', 'interviewing'].includes(j.stage) ? 'selected' : ''}>Interview</option>
                                <option value="offered" ${['offered', 'offer'].includes(j.stage) ? 'selected' : ''}>Offered 🎉</option>
                                <option value="rejected" ${j.stage === 'rejected' ? 'selected' : ''}>Rejected</option>
                                <option value="withdrawn" ${j.stage === 'withdrawn' ? 'selected' : ''}>Withdrawn</option>
                            </select>
                        </div>
                    </td>
                    <td>
                        <button class="btn btn-secondary-sm" onclick="openDetailsModal(${j.id})">📝 Details</button>
                    </td>
                </tr>
                `;
            }

            tbody.innerHTML = rowsHtml || '<tr><td colspan="11" style="text-align:center; padding:30px; color:var(--text-secondary);">No applications match the selected filter. Click [✓ Mark as Applied] on the Applications tab to add applications.</td></tr>';

            // Pagination Controls
            let pBtns = '';
            pBtns += `<button class="page-btn" onclick="changePipePage(${pipeCurrentPage - 1})" ${pipeCurrentPage <= 1 ? 'disabled' : ''}>« Prev</button>`;

            const maxVisible = 5;
            let startP = Math.max(1, pipeCurrentPage - 2);
            let endP = Math.min(totalPages, startP + maxVisible - 1);
            if (endP - startP < maxVisible - 1) {
                startP = Math.max(1, endP - maxVisible + 1);
            }

            for (let p = startP; p <= endP; p++) {
                pBtns += `<button class="page-btn ${p === pipeCurrentPage ? 'active' : ''}" onclick="changePipePage(${p})">${p}</button>`;
            }

            pBtns += `<button class="page-btn" onclick="changePipePage(${pipeCurrentPage + 1})" ${pipeCurrentPage >= totalPages ? 'disabled' : ''}>Next »</button>`;
            controls.innerHTML = pBtns;
        }

        function changePipePage(newPage) {
            const totalPages = Math.max(1, Math.ceil(filteredPipelineJobs.length / pipePageSize));
            if (newPage < 1 || newPage > totalPages) return;
            pipeCurrentPage = newPage;
            renderPipelineTable();
        }

        function changePipePageSize(newSize) {
            pipePageSize = parseInt(newSize, 10) || 25;
            pipeCurrentPage = 1;
            renderPipelineTable();
        }

        function advanceStageDirect(jobId, newStage) {
            changePipelineStage(jobId, newStage);
        }

        async function changePipelineStage(jobId, newStage) {
            const job = ALL_PIPELINE_JOBS.find(j => j.id === jobId);
            if (job) {
                job.stage = newStage;
            }

            // Update in DB records
            const dbJobRef = ALL_DB_JOBS.find(j => j.id === jobId);
            if (dbJobRef) dbJobRef.status = newStage;

            updateStageCountersLocally();
            renderPipelineTable();

            try {
                const res = await fetch(`/api/applications/${jobId}/status`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ status: newStage })
                });
                if (res.ok) {
                    const data = await res.json();
                    showToast(`✓ Job #${jobId} transitioned to ${newStage.toUpperCase()}!`);
                    if (data.summary) updateStageCountersFromSummary(data.summary);
                }
            } catch (err) {
                localStorage.setItem(`app_status_${jobId}`, newStage);
                showToast(`✓ Job #${jobId} transitioned to ${newStage.toUpperCase()} (saved locally).`);
            }
        }

        function updateStageCountersLocally() {
            let active = 0, applied = 0, screening = 0, interview = 0, offered = 0, rejected = 0, withdrawn = 0;
            ALL_PIPELINE_JOBS.forEach(j => {
                const s = j.stage;
                if (s === 'applied') applied++;
                else if (s === 'screening') screening++;
                else if (['interview', 'interviewing'].includes(s)) interview++;
                else if (['offered', 'offer'].includes(s)) offered++;
                else if (s === 'rejected') rejected++;
                else if (s === 'withdrawn') withdrawn++;
            });
            active = applied + screening + interview + offered;

            const cntActive = document.getElementById('cnt-pipe-active');
            const cntApplied = document.getElementById('cnt-pipe-applied');
            const cntScreening = document.getElementById('cnt-pipe-screening');
            const cntInterview = document.getElementById('cnt-pipe-interview');
            const cntOffered = document.getElementById('cnt-pipe-offered');
            const cntRejected = document.getElementById('cnt-pipe-rejected');
            const cntWithdrawn = document.getElementById('cnt-pipe-withdrawn');
            const topPipe = document.getElementById('top-pipeline-count');
            const topPipeSub = document.getElementById('top-pipeline-sub');
            const badgePipe = document.getElementById('badge-pipeline-count');

            if (cntActive) cntActive.innerText = active;
            if (cntApplied) cntApplied.innerText = applied;
            if (cntScreening) cntScreening.innerText = screening;
            if (cntInterview) cntInterview.innerText = interview;
            if (cntOffered) cntOffered.innerText = offered;
            if (cntRejected) cntRejected.innerText = rejected;
            if (cntWithdrawn) cntWithdrawn.innerText = withdrawn;
            if (topPipe) topPipe.innerText = active;
            if (topPipeSub) topPipeSub.innerText = `${applied} Applied • ${screening} Screening • ${interview} Interview`;
            if (badgePipe) badgePipe.innerText = ALL_PIPELINE_JOBS.length;
        }

        function updateStageCountersFromSummary(summary) {
            if (!summary) return;
            const cntActive = document.getElementById('cnt-pipe-active');
            const cntApplied = document.getElementById('cnt-pipe-applied');
            const cntScreening = document.getElementById('cnt-pipe-screening');
            const cntInterview = document.getElementById('cnt-pipe-interview');
            const cntOffered = document.getElementById('cnt-pipe-offered');
            const cntRejected = document.getElementById('cnt-pipe-rejected');
            const cntWithdrawn = document.getElementById('cnt-pipe-withdrawn');
            const topPipe = document.getElementById('top-pipeline-count');
            const topPipeSub = document.getElementById('top-pipeline-sub');
            const badgePipe = document.getElementById('badge-pipeline-count');

            const applied = summary.applied || 0;
            const screening = summary.screening || 0;
            const interview = summary.interview || 0;
            const offered = summary.offered || 0;
            const rejected = summary.rejected || 0;
            const withdrawn = summary.withdrawn || 0;
            const active = summary.all_active !== undefined ? summary.all_active : (applied + screening + interview + offered);
            const total = summary.total_pipeline !== undefined ? summary.total_pipeline : (active + rejected + withdrawn);

            if (cntActive) cntActive.innerText = active;
            if (cntApplied) cntApplied.innerText = applied;
            if (cntScreening) cntScreening.innerText = screening;
            if (cntInterview) cntInterview.innerText = interview;
            if (cntOffered) cntOffered.innerText = offered;
            if (cntRejected) cntRejected.innerText = rejected;
            if (cntWithdrawn) cntWithdrawn.innerText = withdrawn;
            if (topPipe) topPipe.innerText = active;
            if (topPipeSub) topPipeSub.innerText = `${applied} Applied • ${screening} Screening • ${interview} Interview`;
            if (badgePipe) badgePipe.innerText = total;

            // Update Action Queue counters if returned in summary
            if (summary.action_queue_total !== undefined) {
                const aqTotal = summary.action_queue_total;
                const aqHigh = summary.action_queue_high || 0;
                const aqMed = summary.action_queue_medium || 0;

                const topAction = document.getElementById('top-action-count');
                const topActionSub = document.getElementById('top-action-sub');
                const badgeAction = document.getElementById('badge-applications-count');
                const pillAction = document.getElementById('action-queue-summary-pill');
                const cntFilterAll = document.getElementById('cnt-filter-all');
                const cntFilterHigh = document.getElementById('cnt-filter-high');
                const cntFilterMed = document.getElementById('cnt-filter-med');

                if (topAction) topAction.innerText = aqTotal;
                if (topActionSub) topActionSub.innerText = `${aqHigh} High Priority • ${aqMed} Medium`;
                if (badgeAction) badgeAction.innerText = aqTotal;
                if (pillAction) pillAction.innerText = `${aqTotal} Prepared • ${aqHigh} High Priority • ${aqMed} Medium`;
                if (cntFilterAll) cntFilterAll.innerText = aqTotal;
                if (cntFilterHigh) cntFilterHigh.innerText = aqHigh;
                if (cntFilterMed) cntFilterMed.innerText = aqMed;
            }
        }

        // ========================================================
        // APPLICATION DETAILS & NOTES MODAL (Point 10)
        // ========================================================
        function openDetailsModal(jobId) {
            const job = ALL_PIPELINE_JOBS.find(j => j.id === jobId);
            if (!job) return;
            currentModalJobId = jobId;

            const isManual = job.origin === 'manual_entry' || job.score === null || job.score === undefined || isNaN(parseFloat(job.score));
            const matchText = isManual ? 'Manual (—)' : `${parseFloat(job.score).toFixed(1)}%`;
            document.getElementById('modal-title').innerText = `${job.title} — #${job.id}`;
            document.getElementById('modal-sub').innerText = `${job.company} • 📍 ${job.location} • Track: ${job.track} • Match: ${matchText} • Stage: ${job.stage.toUpperCase()}`;
            document.getElementById('modal-notes-url').value = job.url || '#';
            document.getElementById('modal-letter-text').value = job.letter || 'No cover letter draft recorded.';

            // Parse notes
            let notesObj = {};
            try {
                notesObj = JSON.parse(job.notes);
            } catch (e) {
                notesObj = { text: job.notes || '' };
            }

            document.getElementById('modal-notes-recruiter').value = notesObj.recruiter || '';
            document.getElementById('modal-notes-salary').value = notesObj.salary || '';
            document.getElementById('modal-notes-followup').value = notesObj.followup || '';
            document.getElementById('modal-notes-text').value = notesObj.text || '';

            // Build Timeline
            const appliedDate = job.applied_date ? job.applied_date.replace(/T.*/, '') : 'Recent';
            const stages = ['applied', 'screening', 'interview', 'offered'];
            const currentStage = job.stage;
            const isExit = ['rejected', 'withdrawn'].includes(currentStage);

            let timelineHtml = '';
            stages.forEach((st, idx) => {
                let cls = '';
                const stIdx = stages.indexOf(currentStage);
                if (st === currentStage) cls = 'active';
                else if (!isExit && stIdx > idx) cls = 'passed';

                let dateSub = '';
                if (st === 'applied') dateSub = appliedDate;

                timelineHtml += `
                <div class="timeline-step ${cls}">
                    <div class="timeline-dot"></div>
                    <div class="timeline-label">${st}</div>
                    <div style="font-size:10px; color:var(--text-muted); margin-top:2px;">${dateSub}</div>
                </div>
                `;
            });

            if (isExit) {
                timelineHtml += `
                <div class="timeline-step active">
                    <div class="timeline-dot" style="background:var(--accent-coral);"></div>
                    <div class="timeline-label" style="color:var(--accent-coral);">${currentStage}</div>
                </div>
                `;
            }

            document.getElementById('modal-timeline').innerHTML = timelineHtml;
            document.getElementById('app-modal').classList.add('open');
        }

        function closeModal() {
            document.getElementById('app-modal').classList.remove('open');
            currentModalJobId = null;
        }

        function closeModalOnOverlay(e) {
            if (e.target.id === 'app-modal') {
                closeModal();
            }
        }

        function copyModalLetter() {
            const textarea = document.getElementById('modal-letter-text');
            if (textarea) {
                textarea.select();
                navigator.clipboard.writeText(textarea.value);
                showToast('✓ Cover letter copied to clipboard!');
            }
        }

        async function saveModalNotes() {
            if (!currentModalJobId) return;
            const btn = document.getElementById('modal-btn-save');
            btn.disabled = true;
            btn.innerText = 'Saving...';

            const notesPayload = {
                recruiter: document.getElementById('modal-notes-recruiter').value.trim(),
                salary: document.getElementById('modal-notes-salary').value.trim(),
                followup: document.getElementById('modal-notes-followup').value,
                text: document.getElementById('modal-notes-text').value.trim(),
            };
            const notesStr = JSON.stringify(notesPayload);

            // Update in local array
            const job = ALL_PIPELINE_JOBS.find(j => j.id === currentModalJobId);
            if (job) job.notes = notesStr;

            try {
                const res = await fetch(`/api/applications/${currentModalJobId}/status`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ notes: notesStr })
                });

                if (res.ok) {
                    showToast(`✓ Application notes for Job #${currentModalJobId} saved successfully!`);
                } else {
                    throw new Error('API server unavailable');
                }
            } catch (err) {
                localStorage.setItem(`app_notes_${currentModalJobId}`, notesStr);
            } finally {
                btn.disabled = false;
                btn.innerText = '💾 Save Notes';
                closeModal();
            }
        }

        // ========================================================
        // JOB / APPLICATION DELETION LOGIC
        // ========================================================
        let delTargetJobId = null;
        let delTargetCompany = '';
        let delTargetTitle = '';
        let delTargetStatus = '';
        let delTargetPriority = '';

        function promptDeleteJob(jobId) {
            delTargetJobId = jobId;
            const job = ALL_PIPELINE_JOBS.find(j => j.id === jobId) || ALL_DB_JOBS.find(j => j.id === jobId);
            
            let company = job ? job.company : '';
            let title = job ? job.title : '';
            let status = job ? (job.stage || job.status || 'discovered') : 'discovered';
            let priority = job ? (job.priority || 'none') : 'none';

            const cardEl = document.getElementById('card-' + jobId);
            if (cardEl) {
                if (!company) {
                    const badge = cardEl.querySelector('.company-badge');
                    if (badge) company = badge.innerText.trim();
                }
                if (!title) {
                    const titleEl = cardEl.querySelector('.job-title');
                    if (titleEl) title = titleEl.innerText.trim();
                }
                if (cardEl.dataset.priority) priority = cardEl.dataset.priority;
                if (!job) status = 'prepared';
            }

            delTargetCompany = company || `Job #${jobId}`;
            delTargetTitle = title || '';
            delTargetStatus = status;
            delTargetPriority = priority;

            const infoEl = document.getElementById('del-modal-job-info');
            if (infoEl) infoEl.innerText = `${delTargetCompany} — ${delTargetTitle}`;

            const statusEl = document.getElementById('del-modal-job-status');
            if (statusEl) statusEl.innerText = `Current Status: ${delTargetStatus.toUpperCase()}`;

            const protectedStatuses = ['applied', 'screening', 'interview', 'interviewing', 'offered', 'offer', 'rejected', 'withdrawn'];
            const isProtected = protectedStatuses.includes(delTargetStatus.toLowerCase());

            const appliedCheckDiv = document.getElementById('del-modal-applied-check');
            const checkbox = document.getElementById('del-force-applied-checkbox');
            const warningEl = document.getElementById('del-modal-warning');
            const labelEl = document.getElementById('del-applied-status-label');

            if (checkbox) checkbox.checked = false;

            if (isProtected) {
                if (appliedCheckDiv) appliedCheckDiv.style.display = 'block';
                if (labelEl) labelEl.innerText = delTargetStatus.toUpperCase();
                if (warningEl) warningEl.innerHTML = `<span style="color:#ef4444; font-weight:600;">⚠️ Application Pipeline Protection:</span> This job is active in your pipeline. Ordinary deletion is blocked unless you explicitly check the confirmation box below.`;
            } else {
                if (appliedCheckDiv) appliedCheckDiv.style.display = 'none';
                if (warningEl) warningEl.innerText = 'This will permanently delete the job record, along with all associated Stage 1, Stage 2, Stage 3 analyses, cover letter drafts, and skill records.';
            }

            const btn = document.getElementById('del-confirm-btn');
            if (btn) {
                btn.disabled = false;
                btn.innerText = '🗑️ Permanently Delete';
            }

            const modal = document.getElementById('delete-confirm-modal');
            if (modal) modal.classList.add('open');
        }

        function promptDeleteCurrentModalJob() {
            if (!currentModalJobId) return;
            promptDeleteJob(currentModalJobId);
        }

        function closeDeleteConfirmModal() {
            const modal = document.getElementById('delete-confirm-modal');
            if (modal) modal.classList.remove('open');
            const checkbox = document.getElementById('del-force-applied-checkbox');
            if (checkbox) checkbox.checked = false;
            delTargetJobId = null;
        }

        function closeDeleteConfirmModalOnOverlay(e) {
            if (e.target.id === 'delete-confirm-modal') {
                closeDeleteConfirmModal();
            }
        }

        async function executeJobDeletion() {
            if (!delTargetJobId) return;

            const protectedStatuses = ['applied', 'screening', 'interview', 'interviewing', 'offered', 'offer', 'rejected', 'withdrawn'];
            const isProtected = protectedStatuses.includes(delTargetStatus.toLowerCase());
            const checkbox = document.getElementById('del-force-applied-checkbox');
            const forceApplied = checkbox ? checkbox.checked : false;

            if (isProtected && !forceApplied) {
                showToast('⚠️ Please check the confirmation box to delete an applied application.');
                return;
            }

            const btn = document.getElementById('del-confirm-btn');
            if (btn) {
                btn.disabled = true;
                btn.innerText = 'Deleting...';
            }

            const jid = delTargetJobId;
            const company = delTargetCompany;
            const priority = delTargetPriority;

            try {
                const res = await fetch(`/api/jobs/${jid}/delete`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ force_delete_applied: forceApplied })
                });

                const data = await res.json();

                if (res.ok && data.success) {
                    closeDeleteConfirmModal();

                    if (currentModalJobId === jid) {
                        closeModal();
                    }

                    const card = document.getElementById('card-' + jid);
                    if (card) {
                        card.remove();
                        decrementActionQueueCount(priority);
                    }

                    const pIdx = ALL_PIPELINE_JOBS.findIndex(j => j.id === jid);
                    if (pIdx !== -1) {
                        ALL_PIPELINE_JOBS.splice(pIdx, 1);
                    }

                    const dIdx = ALL_DB_JOBS.findIndex(j => j.id === jid);
                    if (dIdx !== -1) {
                        ALL_DB_JOBS.splice(dIdx, 1);
                    }

                    if (data.summary) {
                        updateStageCountersFromSummary(data.summary);
                    } else {
                        updateStageCountersLocally();
                    }

                    filterPipelineTable();
                    filterDatabaseTable();

                    showToast(`✓ Job #${jid} (${company}) deleted successfully.`);
                } else if (res.status === 409) {
                    showToast(`⚠️ Cannot delete: ${data.error || 'Job is protected.'}`);
                    if (btn) {
                        btn.disabled = false;
                        btn.innerText = '🗑️ Permanently Delete';
                    }
                } else {
                    throw new Error(data.error || `Server responded with status ${res.status}`);
                }
            } catch (err) {
                showToast(`❌ Error deleting job: ${err.message}`);
                if (btn) {
                    btn.disabled = false;
                    btn.innerText = '🗑️ Permanently Delete';
                }
            }
        }

        // ========================================================
        // TAB 3: COMPLETE JOB DATABASE ARCHIVE
        // ========================================================
        function filterDatabaseTable() {
            const search = (document.getElementById('db-search').value || '').toLowerCase().trim();
            const status = document.getElementById('db-filter-status').value.toLowerCase();
            const company = document.getElementById('db-filter-company').value.toLowerCase();
            const track = document.getElementById('db-filter-track').value.toLowerCase();
            const priority = document.getElementById('db-filter-priority').value.toLowerCase();
            const source = document.getElementById('db-filter-source').value.toLowerCase();
            const locationEl = document.getElementById('db-filter-location');
            const locFilter = locationEl ? locationEl.value.toLowerCase() : 'all';

            filteredDbJobs = ALL_DB_JOBS.filter(j => {
                if (search) {
                    const fullText = (j.company + ' ' + j.title + ' ' + j.location + ' ' + j.track).toLowerCase();
                    if (!fullText.includes(search)) return false;
                }
                if (status !== 'all') {
                    if (status === 'prepared' && j.status !== 'prepared') return false;
                    else if (status !== 'prepared' && j.status.toLowerCase() !== status) return false;
                }
                if (company !== 'all' && j.company.toLowerCase() !== company) return false;
                if (track !== 'all' && (j.track || '').toLowerCase() !== track) return false;
                if (priority !== 'all' && (j.priority || '').toLowerCase() !== priority) return false;
                if (source !== 'all' && (j.source || '').toLowerCase() !== source) return false;
                if (locFilter !== 'all') {
                    const jLoc = (j.location || '').toLowerCase();
                    if (!jLoc.includes(locFilter)) return false;
                }
                return true;
            });

            dbCurrentPage = 1;
            renderDatabaseTable();
        }

        function renderDatabaseTable() {
            const tbody = document.getElementById('db-table-body');
            const info = document.getElementById('db-pagination-info');
            const controls = document.getElementById('db-pagination-controls');
            if (!tbody) return;

            const total = filteredDbJobs.length;
            const totalPages = Math.max(1, Math.ceil(total / dbPageSize));
            const startIdx = (dbCurrentPage - 1) * dbPageSize;
            const endIdx = Math.min(startIdx + dbPageSize, total);
            const pageItems = filteredDbJobs.slice(startIdx, endIdx);

            info.innerText = `Showing ${total === 0 ? 0 : startIdx + 1}–${endIdx} of ${total} jobs`;

            let rowsHtml = '';
            for (const j of pageItems) {
                const prioClass = j.priority === 'high' ? 'priority-high' : (j.priority === 'medium' ? 'priority-medium' : '');
                const prioLabel = (j.priority || 'none').toUpperCase();
                const langBadge = (j.language_status === 'incompatible' && j.language_tag)
                    ? `<span class="badge-incompatible" title="${escapeHtml(j.language_reason || '')}">🚫 ${escapeHtml(j.language_tag)}</span>`
                    : '';
                rowsHtml += `
                <tr>
                    <td><strong>#${j.id}</strong></td>
                    <td><strong>${escapeHtml(j.company)}</strong></td>
                    <td><a href="${escapeHtml(j.url)}" target="_blank" rel="noopener noreferrer" style="color:var(--text-primary); text-decoration:none; font-weight:600;">${escapeHtml(j.title)}</a></td>
                    <td><span style="color:var(--text-secondary);">${escapeHtml(j.location)}</span></td>
                    <td><span class="track-tag" style="font-size:11px;">${escapeHtml(j.track)}</span></td>
                    <td><span class="score-pill">${parseFloat(j.score).toFixed(1)}%</span></td>
                    <td>${ prioClass ? `<span class="badge ${prioClass}" style="font-size:10px;">${prioLabel}</span>` : `<span style="color:var(--text-muted); font-size:11px;">NONE</span>` }</td>
                    <td><span class="stage-pill stage-${j.status}" style="font-size:10px;">${j.status.toUpperCase()}</span>${langBadge}</td>
                    <td><span style="font-size:11px;">${j.freshness}</span></td>
                    <td>
                        <div style="display:inline-flex; gap:6px; align-items:center;">
                            <a href="${escapeHtml(j.url)}" target="_blank" rel="noopener noreferrer" class="btn btn-secondary-sm">Apply ↗</a>
                            <button class="btn btn-delete-sm" onclick="promptDeleteJob(${j.id})" title="Delete job">🗑️</button>
                        </div>
                    </td>
                </tr>
                `;
            }
            tbody.innerHTML = rowsHtml || '<tr><td colspan="10" style="text-align:center; padding:30px; color:var(--text-secondary);">No historical records match your filter criteria.</td></tr>';

            // Pagination Controls
            let pBtns = '';
            pBtns += `<button class="page-btn" onclick="changeDbPage(${dbCurrentPage - 1})" ${dbCurrentPage <= 1 ? 'disabled' : ''}>« Prev</button>`;

            const maxVisible = 5;
            let startP = Math.max(1, dbCurrentPage - 2);
            let endP = Math.min(totalPages, startP + maxVisible - 1);
            if (endP - startP < maxVisible - 1) {
                startP = Math.max(1, endP - maxVisible + 1);
            }

            for (let p = startP; p <= endP; p++) {
                pBtns += `<button class="page-btn ${p === dbCurrentPage ? 'active' : ''}" onclick="changeDbPage(${p})">${p}</button>`;
            }

            pBtns += `<button class="page-btn" onclick="changeDbPage(${dbCurrentPage + 1})" ${dbCurrentPage >= totalPages ? 'disabled' : ''}>Next »</button>`;
            controls.innerHTML = pBtns;
        }

        function changeDbPage(newPage) {
            const totalPages = Math.max(1, Math.ceil(filteredDbJobs.length / dbPageSize));
            if (newPage < 1 || newPage > totalPages) return;
            dbCurrentPage = newPage;
            renderDatabaseTable();
        }

        function changeDbPageSize(newSize) {
            dbPageSize = parseInt(newSize, 10) || 25;
            dbCurrentPage = 1;
            renderDatabaseTable();
        }

        // General Utilities
        function filterActionJobs(filter, btn) {
            document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
            if (btn) btn.classList.add('active');

            const cards = document.querySelectorAll('#action-jobs-container .job-card');
            cards.forEach(card => {
                const priority = card.getAttribute('data-priority') || '';
                const track = card.getAttribute('data-track') || '';

                if (filter === 'all') {
                    card.style.display = 'block';
                } else if (filter === 'netherlands') {
                    const isNl = card.getAttribute('data-is-nl') === 'true';
                    const loc = (card.getAttribute('data-location') || '').toLowerCase();
                    card.style.display = (isNl || loc.includes('netherlands') || loc.includes('amsterdam') || loc.includes('rotterdam') || loc.includes('utrecht') || loc.includes('eindhoven')) ? 'block' : 'none';
                } else if (filter === 'high' || filter === 'medium') {
                    card.style.display = (priority === filter) ? 'block' : 'none';
                } else if (filter === 'telecom ai') {
                    card.style.display = track.includes('telecom') ? 'block' : 'none';
                } else if (filter === 'network security') {
                    card.style.display = track.includes('security') ? 'block' : 'none';
                }
            });
        }

        function handleActionSearch() {
            const term = document.getElementById('action-search-input').value.toLowerCase().trim();
            const cards = document.querySelectorAll('#action-jobs-container .job-card');
            cards.forEach(card => {
                const comp = card.getAttribute('data-company') || '';
                const title = card.getAttribute('data-title') || '';
                if (comp.includes(term) || title.includes(term)) {
                    card.style.display = 'block';
                } else {
                    card.style.display = 'none';
                }
            });
        }

        function escapeHtml(text) {
            if (!text) return '';
            const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;' };
            return text.toString().replace(/[&<>"']/g, m => map[m]);
        }

        // ==========================================
        // Temporary Pipeline Run Modal & Execution
        // ==========================================
        let pipelineRunEventSource = null;
        let isPipelineRunning = false;

        function openPipelineRunModal() {
            if (isPipelineRunning) return;
            const modal = document.getElementById('pipeline-run-modal');
            if (!modal) return;

            // Reset modal views
            document.getElementById('pipe-run-progress-view').style.display = 'block';
            document.getElementById('pipe-run-complete-view').style.display = 'none';

            // Reset progress bars and labels
            const fillEl = document.getElementById('run-master-fill');
            if (fillEl) {
                fillEl.style.width = '0%';
                fillEl.style.backgroundColor = '';
            }
            const pctEl = document.getElementById('run-master-pct');
            if (pctEl) {
                pctEl.innerText = '0%';
                pctEl.style.color = '';
            }
            document.getElementById('run-current-stage-title').innerText = 'Initializing autonomous pipeline...';
            const calloutEl = document.getElementById('run-live-callout');
            if (calloutEl) {
                calloutEl.innerText = 'Current: Connecting to European sources...';
                calloutEl.style.borderLeftColor = '';
                calloutEl.style.color = '';
            }
            const spRing = document.querySelector('.run-spinner-ring');
            if (spRing) {
                spRing.style.borderTopColor = '';
                spRing.style.animation = '';
            }
            const btnCancel = document.getElementById('btn-pipeline-cancel');
            if (btnCancel) btnCancel.innerText = 'Cancel Run';

            // Reset checklist
            for (let i = 1; i <= 5; i++) {
                const el = document.getElementById('chk-step-' + i);
                if (el) {
                    el.className = 'run-check-item';
                    const icon = el.querySelector('.check-icon');
                    if (icon) {
                        icon.innerText = '○';
                        icon.style.color = '';
                    }
                }
            }

            // Reset detail boxes
            const statCol = document.getElementById('stat-collect-total');
            if (statCol) statCol.innerText = 'Waiting...';
            ['eures', 'arbeitnow'].forEach(k => {
                const ch = document.getElementById('chip-' + k);
                if (ch) {
                    ch.className = 'source-chip';
                    const names = { eures: 'EURES', arbeitnow: 'Arbeitnow' };
                    ch.innerText = (names[k] || k) + ': pending';
                }
            });
            ['adzuna', 'theirstack', 'jsearch'].forEach(k => {
                const ch = document.getElementById('chip-' + k);
                if (ch) {
                    ch.className = 'source-chip disabled';
                    ch.style.opacity = '0.65';
                    const names = { adzuna: 'Adzuna', theirstack: 'TheirStack', jsearch: 'JSearch' };
                    ch.innerText = '⊘ ' + (names[k] || k) + ': disabled — API key not configured';
                }
            });

            const statDedupe = document.getElementById('stat-dedupe-result');
            if (statDedupe) statDedupe.innerText = 'Pending';
            const lIng = document.getElementById('line-dedupe-collected');
            if (lIng) lIng.innerText = '○ Ingested jobs (this run): —';
            const lDup = document.getElementById('line-dedupe-dupes');
            if (lDup) lDup.innerText = '○ Duplicates identified: —';
            const lUniq = document.getElementById('line-dedupe-unique');
            if (lUniq) lUniq.innerText = '→ Net new unique jobs (this run): —';

            const fillS1 = document.getElementById('fill-stage1');
            if (fillS1) fillS1.style.width = '0%';
            const statS1P = document.getElementById('stat-stage1-progress');
            if (statS1P) statS1P.innerText = 'Pending';
            const statS1Pass = document.getElementById('stat-stage1-passed');
            if (statS1Pass) statS1Pass.innerText = 'Send to Stage 2: —';
            const statS1Rej = document.getElementById('stat-stage1-rejected');
            if (statS1Rej) statS1Rej.innerText = 'Rejected: —';

            const fillS2 = document.getElementById('fill-stage2');
            if (fillS2) fillS2.style.width = '0%';
            const statS2P = document.getElementById('stat-stage2-progress');
            if (statS2P) statS2P.innerText = 'Pending';
            const statS2Str = document.getElementById('stat-stage2-strong');
            if (statS2Str) statS2Str.innerText = 'Strong matches: —';
            const statS2Brd = document.getElementById('stat-stage2-borderline');
            if (statS2Brd) statS2Brd.innerText = 'Borderline: —';

            const statFin = document.getElementById('stat-final-status');
            if (statFin) statFin.innerText = 'Pending';
            ['db', 'queue', 'market'].forEach(k => {
                const it = document.getElementById('fitem-' + k);
                if (it) {
                    it.className = 'final-item';
                    if (k === 'db') it.innerText = '○ Job database updated';
                    if (k === 'queue') it.innerText = '○ Application queue updated';
                    if (k === 'market') it.innerText = '○ Market intelligence updated';
                }
            });

            modal.style.display = 'flex';
            startPipelineExecution();
        }

        function closePipelineRunModal() {
            const modal = document.getElementById('pipeline-run-modal');
            if (modal) modal.style.display = 'none';
            if (pipelineRunEventSource) {
                pipelineRunEventSource.close();
                pipelineRunEventSource = null;
            }
            const completed = !isPipelineRunning && document.getElementById('pipe-run-complete-view').style.display === 'block';
            isPipelineRunning = false;
            if (completed) window.location.reload();
        }

        let latestPipelineSummary = null;

        function viewNewJobsAndClose() {
            const summary = latestPipelineSummary || window.latestPipelineSummary;
            const hasShortlist = summary && (summary.shortlisted > 0);
            const targetTab = hasShortlist ? 'applications' : 'database';
            localStorage.setItem('active_nav_tab', targetTab);
            closePipelineRunModal();
            switchNavTab(targetTab);
        }

        function handlePipelineStep(step) {
            const fill = document.getElementById('run-master-fill');
            const pct = document.getElementById('run-master-pct');
            const title = document.getElementById('run-current-stage-title');
            const callout = document.getElementById('run-live-callout');

            if (step.stage !== 'error' && step.status !== 'failed' && step.stage !== 'cancelled' && step.status !== 'cancelled') {
                if (fill && step.percent !== undefined) fill.style.width = step.percent + '%';
                if (pct && step.percent !== undefined) pct.innerText = step.percent + '%';
            }
            if (callout && step.callout) callout.innerText = 'Current: ' + step.callout;

            const setStepActive = (num) => {
                for (let i = 1; i <= 5; i++) {
                    const it = document.getElementById('chk-step-' + i);
                    if (!it) continue;
                    const ic = it.querySelector('.check-icon');
                    if (i < num) {
                        it.className = 'run-check-item done';
                        if (ic) ic.innerText = '✓';
                    } else if (i === num) {
                        it.className = 'run-check-item active';
                        if (ic) ic.innerText = '●';
                    } else {
                        it.className = 'run-check-item';
                        if (ic) ic.innerText = '○';
                    }
                }
            };

            if (step.stage === 'init') {
                setStepActive(1);
                if (title) title.innerText = 'Connecting to European sources...';
            } else if (step.stage === 'collect') {
                setStepActive(1);
                if (title) title.innerText = '1. Multi-Source Collection';
                const d = step.data || {};
                const chipsContainer = document.getElementById('detail-collect-chips');
                if (chipsContainer && d.sources_summary && Object.keys(d.sources_summary).length > 0) {
                    let html = '';
                    const hasProviders = Boolean(d.sources_summary.EURES || d.sources_summary.Arbeitnow || d.sources_summary.Adzuna || d.sources_summary.TheirStack || d.sources_summary.JSearch);
                    for (const [k, v] of Object.entries(d.sources_summary)) {
                        if (k === 'layer1_broad_market' && hasProviders) {
                            continue;
                        }
                        const cleanName = k.replace('greenhouse:', '').replace('lever:', '').replace('ashby:', '');
                        if (typeof v === 'object' && v !== null) {
                            const status = v.status || '';
                            const fetched = v.fetched !== undefined ? v.fetched : (v.total_fetched !== undefined ? v.total_fetched : 0);
                            const saved = v.saved !== undefined ? v.saved : (v.new_jobs_saved !== undefined ? v.new_jobs_saved : 0);
                            const dupes = v.duplicates !== undefined ? v.duplicates : (v.duplicates_skipped !== undefined ? v.duplicates_skipped : 0);
                            const errors = v.errors || 0;
                            if (status.includes('disabled')) {
                                html += `<span class="source-chip disabled" style="opacity:0.65">⊘ ${escapeHtml(cleanName)}: ${escapeHtml(status)}</span> `;
                            } else if (status.includes('rate-limited') || status.includes('unavailable')) {
                                html += `<span class="source-chip" style="opacity:0.85; border-color:#e0a800; color:#e0a800;">⚠ ${escapeHtml(cleanName)}: ${escapeHtml(status)}</span> `;
                            } else if (errors > 0 && fetched === 0) {
                                html += `<span class="source-chip error">✗ ${escapeHtml(cleanName)}: error</span> `;
                            } else {
                                html += `<span class="source-chip done">✓ ${escapeHtml(cleanName)}: ${fetched} fetched · ${saved} new · ${dupes} dup</span> `;
                            }
                        } else {
                            html += `<span class="source-chip done">✓ ${escapeHtml(cleanName)}: ${v} new</span> `;
                        }
                    }
                    chipsContainer.innerHTML = html;
                } else if (chipsContainer && d.source && d.source !== 'Layer 1 Broad Market' && d.source !== 'Layer 1 Complete') {
                    const chipId = 'chip-' + d.source.replace(/[^a-zA-Z0-9]/g, '-').toLowerCase();
                    let chip = document.getElementById(chipId);
                    if (!chip) {
                        chip = document.createElement('span');
                        chip.id = chipId;
                        chip.className = 'source-chip done';
                        chipsContainer.appendChild(chip);
                    }
                    const fetched = d.fetched !== undefined ? d.fetched : 0;
                    const saved = d.saved !== undefined ? d.saved : 0;
                    const dupes = d.duplicates !== undefined ? d.duplicates : 0;
                    const errors = d.errors || 0;
                    if (errors > 0) {
                        chip.className = 'source-chip error';
                        chip.innerText = `✗ ${d.source}: error`;
                    } else {
                        chip.className = 'source-chip done';
                        chip.innerText = `✓ ${d.source}: ${fetched} fetched · ${saved} new · ${dupes} dup`;
                    }
                }
                const sTot = document.getElementById('stat-collect-total');
                if (sTot) sTot.innerText = (d.total !== undefined ? d.total : '...') + ' jobs collected';
            } else if (step.stage === 'dedupe') {
                setStepActive(2);
                if (title) title.innerText = '2. Deduplication & Capped Lookback';
                const d = step.data || {};
                const lIng = document.getElementById('line-dedupe-collected');
                if (lIng) lIng.innerText = `✓ ${d.collected !== undefined ? d.collected : 0} collected`;
                const lDup = document.getElementById('line-dedupe-dupes');
                if (lDup) lDup.innerText = `✓ ${d.duplicates !== undefined ? d.duplicates : 0} duplicates skipped`;
                const lUniq = document.getElementById('line-dedupe-unique');
                if (lUniq) lUniq.innerText = `→ ${d.new_jobs !== undefined ? d.new_jobs : 0} new unique jobs`;
                const sDed = document.getElementById('stat-dedupe-result');
                if (sDed) sDed.innerText = `${d.new_jobs !== undefined ? d.new_jobs : 0} new jobs`;
            } else if (step.stage === 'stage1') {
                setStepActive(3);
                if (title) title.innerText = '3. Stage 1 — Relevance screening';
                const d = step.data || {};
                const total = d.total || 0;
                const current = d.current || 0;
                const pct = total > 0 ? Math.round((current / total) * 100) : 100;
                const fillS1 = document.getElementById('fill-stage1');
                if (fillS1) fillS1.style.width = pct + '%';
                const s1P = document.getElementById('stat-stage1-progress');
                if (s1P) s1P.innerText = total > 0 ? `${current} / ${total}` : 'Up to date';
                const s1Pass = document.getElementById('stat-stage1-passed');
                if (s1Pass) s1Pass.innerText = `Send to Stage 2: ${d.passed !== undefined ? d.passed : '—'}`;
                const s1Rej = document.getElementById('stat-stage1-rejected');
                if (s1Rej) s1Rej.innerText = `Rejected: ${d.rejected !== undefined ? d.rejected : '—'}`;
            } else if (step.stage === 'stage2') {
                setStepActive(4);
                if (title) title.innerText = '4. Stage 2 — Candidate matching';
                const d = step.data || {};
                const total = d.total || 0;
                const current = d.current || 0;
                const pct = total > 0 ? Math.round((current / total) * 100) : 100;
                const fillS2 = document.getElementById('fill-stage2');
                if (fillS2) fillS2.style.width = pct + '%';
                const s2P = document.getElementById('stat-stage2-progress');
                if (s2P) s2P.innerText = total > 0 ? `${current} / ${total}` : 'Up to date';
                const s2Str = document.getElementById('stat-stage2-strong');
                if (s2Str) s2Str.innerText = `Strong matches: ${d.strong !== undefined ? d.strong : '—'}`;
                const s2Brd = document.getElementById('stat-stage2-borderline');
                if (s2Brd) s2Brd.innerText = `Borderline: ${d.borderline !== undefined ? d.borderline : '—'}`;
            } else if (step.stage === 'final') {
                setStepActive(5);
                if (title) title.innerText = '5. Final update';
                const d = step.data || {};
                const fDb = document.getElementById('fitem-db');
                if (fDb) { fDb.className = d.db ? 'final-item done' : 'final-item active'; fDb.innerText = (d.db ? '✓ ' : '● ') + 'Job database updated'; }
                const fQ = document.getElementById('fitem-queue');
                if (fQ) { fQ.className = d.queue ? 'final-item done' : 'final-item'; fQ.innerText = (d.queue ? '✓ ' : '○ ') + 'Application queue updated'; }
                const fM = document.getElementById('fitem-market');
                if (fM) { fM.className = d.market ? 'final-item done' : 'final-item'; fM.innerText = (d.market ? '✓ ' : '○ ') + 'Market intelligence updated'; }
                const statFin = document.getElementById('stat-final-status');
                if (statFin) statFin.innerText = (d.db && d.queue && d.market) ? 'Updated' : 'Processing...';
            } else if (step.stage === 'complete' || step.status === 'completed') {
                if (fill) {
                    fill.style.width = '100%';
                    fill.style.backgroundColor = '#10b981';
                }
                if (pct) {
                    pct.innerText = '100%';
                    pct.style.color = '#10b981';
                }
                for (let i = 1; i <= 5; i++) {
                    const it = document.getElementById('chk-step-' + i);
                    if (it) {
                        it.className = 'run-check-item done';
                        const ic = it.querySelector('.check-icon');
                        if (ic) ic.innerText = '✓';
                    }
                }

                setTimeout(() => {
                    document.getElementById('pipe-run-progress-view').style.display = 'none';
                    document.getElementById('pipe-run-complete-view').style.display = 'block';

                    // Update completion metrics
                    const s = step.summary || {};
                    const mCol = document.getElementById('comp-metric-collected');
                    if (mCol) mCol.innerText = s.collected !== undefined ? s.collected : 0;
                    const mDup = document.getElementById('comp-metric-dupes');
                    if (mDup) mDup.innerText = s.duplicates !== undefined ? s.duplicates : 0;
                    const mFiltered = document.getElementById('comp-metric-filtered');
                    if (mFiltered) mFiltered.innerText = s.filtered !== undefined ? s.filtered : 0;
                    const mNew = document.getElementById('comp-metric-new');
                    if (mNew) mNew.innerText = s.new_jobs !== undefined ? s.new_jobs : 0;

                    const mS1e = document.getElementById('comp-metric-s1-eval');
                    if (mS1e) mS1e.innerText = s.stage1_evaluated !== undefined ? s.stage1_evaluated : (s.funnel && s.funnel.stage1 ? s.funnel.stage1.evaluated : 0);
                    const mS1p = document.getElementById('comp-metric-s1-pass');
                    if (mS1p) mS1p.innerText = s.stage1_passed !== undefined ? s.stage1_passed : (s.funnel && s.funnel.stage1 ? s.funnel.stage1.passed : 0);
                    const mS1sv = document.getElementById('comp-metric-s1-source-verif');
                    if (mS1sv) mS1sv.innerText = s.stage1_source_verification !== undefined ? s.stage1_source_verification : (s.funnel && s.funnel.stage1 ? s.funnel.stage1.source_verification : 0);
                    const mS1r = document.getElementById('comp-metric-s1-rejected');
                    if (mS1r) mS1r.innerText = s.stage1_rejected !== undefined ? s.stage1_rejected : (s.funnel && s.funnel.stage1 ? s.funnel.stage1.rejected : 0);

                    const mS2in = document.getElementById('comp-metric-stage2-input');
                    if (mS2in) mS2in.innerText = s.stage2_input !== undefined ? s.stage2_input : (s.funnel && s.funnel.stage2 ? s.funnel.stage2.input : (s.stage1_passed || 0));
                    const mS2p = document.getElementById('comp-metric-s2-pass');
                    if (mS2p) mS2p.innerText = s.stage2_sent_to_stage3 !== undefined ? s.stage2_sent_to_stage3 : (s.stage2_passed !== undefined ? s.stage2_passed : (s.funnel && s.funnel.stage2 ? s.funnel.stage2.passed : 0));
                    const mS2rv = document.getElementById('comp-metric-s2-review');
                    if (mS2rv) mS2rv.innerText = s.stage2_manual_candidate_check !== undefined ? s.stage2_manual_candidate_check : (s.funnel && s.funnel.stage2 ? s.funnel.stage2.manual_candidate_check : 0);
                    const mS2sv = document.getElementById('comp-metric-s2-source-verif');
                    if (mS2sv) mS2sv.innerText = s.stage2_source_verification !== undefined ? s.stage2_source_verification : (s.funnel && s.funnel.stage2 ? s.funnel.stage2.source_verification : 0);
                    const mS2rej = document.getElementById('comp-metric-s2-rejected');
                    if (mS2rej) mS2rej.innerText = s.stage2_rejected !== undefined ? s.stage2_rejected : (s.funnel && s.funnel.stage2 ? s.funnel.stage2.rejected : 0);

                    const mS2 = document.getElementById('comp-metric-stage2');
                    if (mS2) {
                        mS2.innerText = s.stage2_evaluated !== undefined ? s.stage2_evaluated : (s.funnel && s.funnel.stage2 ? s.funnel.stage2.evaluated : 0);
                    }
                    const mShort = document.getElementById('comp-metric-shortlist');
                    if (mShort) mShort.innerText = s.shortlisted !== undefined ? s.shortlisted : 0;

                    const s3 = s.stage3 || {};
                    const s3Entered = s.stage3_entered !== undefined ? s.stage3_entered : (s3.entered !== undefined ? s3.entered : 0);
                    const s3Approved = s.stage3_approved !== undefined ? s.stage3_approved : (s3.approved !== undefined ? s3.approved : (s.shortlisted || 0));
                    const s3NeedsReview = s.stage3_needs_review !== undefined ? s.stage3_needs_review : (s3.needs_review !== undefined ? s3.needs_review : 0);
                    const s3Rejected = s.stage3_rejected !== undefined ? s.stage3_rejected : (s3.rejected !== undefined ? s3.rejected : 0);
                    const clGen = s.cover_letters_generated !== undefined ? s.cover_letters_generated : (s3.cover_letters_generated !== undefined ? s3.cover_letters_generated : 0);
                    const clPend = s.cover_letters_pending !== undefined ? s.cover_letters_pending : (s3.cover_letters_pending !== undefined ? s3.cover_letters_pending : 0);
                    const clFail = s.cover_letters_failed !== undefined ? s.cover_letters_failed : (s3.cover_letters_failed !== undefined ? s3.cover_letters_failed : 0);

                    const elS3Ent = document.getElementById('comp-metric-s3-entered');
                    if (elS3Ent) elS3Ent.innerText = s3Entered;
                    const elS3App = document.getElementById('comp-metric-s3-approved');
                    if (elS3App) elS3App.innerText = s3Approved;
                    const elS3Rev = document.getElementById('comp-metric-s3-review');
                    if (elS3Rev) elS3Rev.innerText = s3NeedsReview;
                    const elS3Rej = document.getElementById('comp-metric-s3-rejected');
                    if (elS3Rej) elS3Rej.innerText = s3Rejected;
                    const elCL = document.getElementById('comp-metric-cover-letters');
                    if (elCL) elCL.innerText = `${clGen} Generated · ${clPend} Pending${clFail > 0 ? ` · ${clFail} Failed` : ''}`;

                    const reasonsBox = document.getElementById('comp-s3-reasons-box');
                    const reasonsList = document.getElementById('comp-s3-reasons-list');
                    const reasons = s.stage3_rejection_reasons || s3.rejection_reasons || {};
                    const reasonEntries = Object.entries(reasons);
                    if (reasonsBox && reasonsList) {
                        if (s3Rejected > 0 && reasonEntries.length > 0) {
                            reasonsBox.style.display = 'block';
                            reasonsList.innerHTML = reasonEntries.map(([r, c]) => `
                                <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid rgba(255,255,255,0.06); padding: 3px 0;">
                                    <span>${escapeHtml(r)}</span>
                                    <span style="background: rgba(239,68,68,0.25); color: #fca5a5; font-weight: 700; padding: 1px 7px; border-radius: 10px; font-size: 11px;">${c}</span>
                                </div>
                            `).join('');
                        } else {
                            reasonsBox.style.display = 'none';
                        }
                    }

                    const s1ReasonsBox = document.getElementById('comp-s1-reasons-box');
                    const s1ReasonsList = document.getElementById('comp-s1-reasons-list');
                    const s1Reasons = s.stage1_rejection_reasons || (s.funnel && s.funnel.stage1 ? s.funnel.stage1.rejection_reasons : {}) || {};
                    const s1ReasonEntries = Object.entries(s1Reasons);
                    if (s1ReasonsBox && s1ReasonsList) {
                        if (s1ReasonEntries.length > 0) {
                            s1ReasonsBox.style.display = 'block';
                            s1ReasonsList.innerHTML = s1ReasonEntries.map(([r, c]) => `
                                <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid rgba(255,255,255,0.06); padding: 3px 0;">
                                    <span>${escapeHtml(r)}</span>
                                    <span style="background: rgba(239,68,68,0.25); color: #fca5a5; font-weight: 700; padding: 1px 7px; border-radius: 10px; font-size: 11px;">${c}</span>
                                </div>
                            `).join('');
                        } else {
                            s1ReasonsBox.style.display = 'none';
                        }
                    }

                    const compFunnelBody = document.getElementById('comp-funnel-loss-body');
                    if (compFunnelBody) {
                        const fSaved = s.new_jobs || 0;
                        const fS1e = s.stage1_evaluated !== undefined ? s.stage1_evaluated : (s.funnel && s.funnel.stage1 ? s.funnel.stage1.evaluated : 0);
                        const fS1p = s.stage1_passed !== undefined ? s.stage1_passed : (s.funnel && s.funnel.stage1 ? s.funnel.stage1.passed : 0);
                        const fS1r = s.stage1_rejected !== undefined ? s.stage1_rejected : (s.funnel && s.funnel.stage1 ? s.funnel.stage1.rejected : 0);
                        const fS1sv = s.stage1_source_verification !== undefined ? s.stage1_source_verification : (s.funnel && s.funnel.stage1 ? s.funnel.stage1.source_verification : 0);
                        const fS2e = s.stage2_evaluated !== undefined ? s.stage2_evaluated : (s.funnel && s.funnel.stage2 ? s.funnel.stage2.evaluated : 0);
                        const fS2p = s.stage2_passed !== undefined ? s.stage2_passed : (s.funnel && s.funnel.stage2 ? s.funnel.stage2.passed : 0);
                        const fS2rv = s.stage2_needs_review !== undefined ? s.stage2_needs_review : (s.funnel && s.funnel.stage2 ? s.funnel.stage2.needs_review : 0);
                        const fS2sv = s.stage2_source_verification !== undefined ? s.stage2_source_verification : (s.funnel && s.funnel.stage2 ? s.funnel.stage2.source_verification : 0);
                        const fS2r = s.stage2_rejected !== undefined ? s.stage2_rejected : (s.funnel && s.funnel.stage2 ? s.funnel.stage2.rejected : 0);
                        const fS3e = s3Entered;
                        const fS3a = s3Approved;
                        const fS3rv = s3NeedsReview;
                        const fS3r = s3Rejected;
                        compFunnelBody.innerText = `${fSaved} new jobs
  ↓
${fS1e} Stage 1 evaluated
  ↓
${fS1p} Stage 1 → Stage 2
${fS1r} Stage 1 rejected
${fS1sv} source verification
  ↓
${fS2e} Stage 2 evaluated
  ↓
${fS2p} Stage 3 entered
${fS2rv} manual candidate check
${fS2sv} source verification
${fS2r} Stage 2 rejected
  ↓
${fS3a} action plan (approved)
${fS3rv} manual candidate check
${fS3r} Stage 3 rejected`;
                    }

                    const subtitle = document.getElementById('complete-subtitle');
                    if (subtitle) {
                        if (s.new_jobs > 0) {
                            const s2Detail = (s.stage2_new_evaluated || 0) > 0
                                ? `${s.stage2_new_evaluated} passed to Stage 3`
                                : `${s.stage2_new_rejected || 0} rejected by qualification`;
                            subtitle.innerText = `${s.new_jobs} new jobs saved; ${s2Detail}; ${s.stage2_pending_verification || 0} awaiting source verification`;
                        } else if (s.stage1_evaluated > 0) {
                            subtitle.innerText = `${s.stage1_evaluated} queued jobs evaluated`;
                        } else {
                            subtitle.innerText = `${s.new_jobs || 0} new jobs saved; ${s.filtered || 0} filtered; ${s.stage2_pending_verification || 0} awaiting verification`;
                        }
                    }

                    // Render dynamic track breakdown pills
                    const domGrid = document.getElementById('comp-domains-grid');
                    if (domGrid && s.domains) {
                        let domHtml = '';
                        for (const [dName, dCount] of Object.entries(s.domains)) {
                            domHtml += `
                                <div class="domain-pill-card">
                                    <span class="domain-name">${escapeHtml(dName)}</span>
                                    <span class="domain-val">${dCount}</span>
                                </div>
                            `;
                        }
                        domGrid.innerHTML = domHtml || '<span>No new shortlisted opportunities</span>';
                    }

                    window.latestPipelineSummary = s;
                    latestPipelineSummary = s;

                    const qTitle = document.getElementById('comp-queue-title');
                    const qSub = document.getElementById('comp-queue-sub');
                    const vBtn = document.getElementById('btn-view-pipeline-results');

                    const shortlistedCount = s.shortlisted || 0;
                    if (shortlistedCount > 0) {
                        if (qTitle) qTitle.innerText = `Application queue: ${s.queue_before !== undefined ? s.queue_before : 0} → ${s.queue_after !== undefined ? s.queue_after : (s.queue_before || 0) + shortlistedCount}`;
                        if (qSub) qSub.innerText = `${shortlistedCount} new high-priority job${shortlistedCount > 1 ? 's' : ''} with tailored cover letters ready in Action Queue.`;
                        if (vBtn) vBtn.innerText = `View Action Queue (${shortlistedCount} Ready) ➔`;
                    } else {
                        const currentQ = s.queue_after !== undefined ? s.queue_after : (s.queue_before || 0);
                        if (qTitle) qTitle.innerText = `Application queue: ${currentQ} (Unchanged)`;
                        if (qSub) qSub.innerText = (s.new_jobs > 0)
                            ? `All ${s.new_jobs} newly discovered jobs have been saved to the Job Database Archive. None met strict automated shortlisting criteria for the Action Queue.`
                            : `All discovered vacancies are already recorded. Job Database Archive is fully up to date.`;
                        if (vBtn) {
                            const totalJobs = s.database_total || (s.new_jobs ? `${s.new_jobs} New` : 'All');
                            vBtn.innerText = `View Job Database Archive (${totalJobs} Jobs) ➔`;
                        }
                    }

                    // Update Header
                    const hStatus = document.getElementById('header-status-text');
                    if (hStatus) hStatus.innerText = 'Up to date';

                    const hLastRun = document.getElementById('header-last-run');
                    if (hLastRun && step.last_run) {
                        hLastRun.innerText = `Last run: ${step.last_run}`;
                    }

                    // Refresh the database count immediately; closing the modal reloads job cards.
                    for (const id of ['top-database-count', 'badge-database-count']) {
                        const count = document.getElementById(id);
                        if (count && s.database_total !== undefined) count.innerText = s.database_total;
                    }
                    // Update dashboard count badges
                    const topAction = document.getElementById('top-action-count');
                    if (topAction && s.queue_after !== undefined) topAction.innerText = s.queue_after;
                    const badgeAction = document.getElementById('badge-applications-count');
                    if (badgeAction && s.queue_after !== undefined) badgeAction.innerText = s.queue_after;

                    isPipelineRunning = false;
                    const toastMsg = s.new_jobs > 0 
                        ? `🎉 Pipeline completed! ${s.new_jobs} new jobs processed.`
                        : `✓ Pipeline completed! Database is fully up to date.`;
                    showToast(toastMsg);
                }, 600);
            } else if (step.stage === 'error' || step.status === 'failed') {
                isPipelineRunning = false;
                if (title) title.innerText = '⚠️ Pipeline Execution Failed';
                if (callout) {
                    callout.innerText = 'Failed: ' + (step.callout || step.error || 'An error occurred during execution.');
                    callout.style.borderLeftColor = '#ef4444';
                    callout.style.color = '#fca5a5';
                }
                if (pct) {
                    pct.innerText = 'Failed';
                    pct.style.color = '#ef4444';
                }
                if (fill) {
                    fill.style.backgroundColor = '#ef4444';
                }
                const spRing = document.querySelector('.run-spinner-ring');
                if (spRing) {
                    spRing.style.borderTopColor = '#ef4444';
                    spRing.style.animation = 'none';
                }
                for (let i = 1; i <= 5; i++) {
                    const it = document.getElementById('chk-step-' + i);
                    if (it && it.classList.contains('active')) {
                        it.className = 'run-check-item failed';
                        const ic = it.querySelector('.check-icon');
                        if (ic) {
                            ic.innerText = '✗';
                            ic.style.color = '#ef4444';
                        }
                    }
                }
                const hStatus = document.getElementById('header-status-text');
                if (hStatus) {
                    hStatus.innerText = 'Run Failed';
                    hStatus.style.color = '#ef4444';
                }
                const btnCancel = document.getElementById('btn-pipeline-cancel');
                if (btnCancel) btnCancel.innerText = 'Close';
                showToast('❌ ' + (step.error || 'Pipeline execution failed.'));
            } else if (step.stage === 'cancelled' || step.status === 'cancelled') {
                isPipelineRunning = false;
                if (title) title.innerText = 'Pipeline Execution Cancelled';
                if (callout) {
                    callout.innerText = 'Cancelled: ' + (step.callout || 'Pipeline run was cancelled.');
                    callout.style.borderLeftColor = '#f59e0b';
                    callout.style.color = '#fde68a';
                }
                if (pct) {
                    pct.innerText = 'Cancelled';
                    pct.style.color = '#f59e0b';
                }
                if (fill) fill.style.backgroundColor = '#f59e0b';
                const spRing = document.querySelector('.run-spinner-ring');
                if (spRing) {
                    spRing.style.borderTopColor = '#f59e0b';
                    spRing.style.animation = 'none';
                }
                const hStatus = document.getElementById('header-status-text');
                if (hStatus) {
                    hStatus.innerText = 'Run Cancelled';
                    hStatus.style.color = '#f59e0b';
                }
                const btnCancel = document.getElementById('btn-pipeline-cancel');
                if (btnCancel) btnCancel.innerText = 'Close';
                showToast('Pipeline run cancelled.');
            }
        }

        function startPipelineExecution() {
            isPipelineRunning = true;
            if (window.location.protocol.startsWith('http')) {
                try {
                    const es = new EventSource('/api/pipeline/run-stream');
                    pipelineRunEventSource = es;
                    es.onmessage = function(e) {
                        try {
                            const step = JSON.parse(e.data);
                            handlePipelineStep(step);
                            if (step.stage === 'complete' || step.stage === 'error' || step.status === 'failed' || step.status === 'cancelled') {
                                es.close();
                                pipelineRunEventSource = null;
                            }
                        } catch(err) {
                            console.error('Error parsing SSE data:', err);
                        }
                    };
                    es.onerror = function() {
                        es.close();
                        pipelineRunEventSource = null;
                        if (isPipelineRunning && document.getElementById('run-master-pct').innerText !== '100%') {
                            handlePipelineStep({
                                stage: 'error',
                                status: 'failed',
                                callout: 'Connection to server interrupted. Please check server logs and retry.',
                                error: 'Connection lost'
                            });
                        }
                    };
                    return;
                } catch(err) {
                    console.warn('EventSource failed:', err);
                }
            }
            handlePipelineStep({
                stage: 'error',
                status: 'failed',
                callout: 'Server not reachable via HTTP.',
                error: 'HTTP required'
            });
        }


        // ========================================================
        // Career Strategy & History Management
        // ========================================================
        async function refreshCareerStrategy() {
            const btn = document.getElementById('btn-refresh-strategy');
            const oldHtml = btn ? btn.innerHTML : '';
            if (btn) {
                btn.disabled = true;
                btn.innerHTML = '⏳ Analyzing Market & Profile...';
            }
            showToast('Starting AI Career Strategy evaluation...');
            try {
                localStorage.setItem('active_nav_tab', 'market');
                const res = await fetch('/api/market/career-strategy/refresh', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' }
                });
                const data = await res.json();
                if (data.success) {
                    showToast('AI Career Strategy successfully refreshed!');
                    setTimeout(() => {
                        location.reload();
                    }, 800);
                } else {
                    showToast('Error: ' + (data.error || 'Failed to refresh strategy'));
                    if (btn) {
                        btn.disabled = false;
                        btn.innerHTML = oldHtml;
                    }
                }
            } catch (err) {
                showToast('Network error: ' + err.message);
                if (btn) {
                    btn.disabled = false;
                    btn.innerHTML = oldHtml;
                }
            }
        }

        async function openStrategyHistoryModal() {
            const modal = document.getElementById('strategy-history-modal');
            const listEl = document.getElementById('strategy-history-list');
            if (!modal || !listEl) return;

            modal.classList.add('open');
            listEl.innerHTML = '<div style="text-align: center; padding: 30px; color: var(--text-muted);">Fetching analysis history...</div>';

            try {
                const res = await fetch('/api/market/career-strategy/history');
                const data = await res.json();
                const history = data.history || [];

                if (history.length === 0) {
                    listEl.innerHTML = '<div style="text-align: center; padding: 30px; color: var(--text-muted);">No historical analyses recorded yet.</div>';
                    return;
                }

                let html = '<div style="display: flex; flex-direction: column; gap: 12px;">';
                history.forEach(item => {
                    const dateStr = item.generated_at ? item.generated_at.replace('T', ' ').substring(0, 16) + ' UTC' : 'Unknown date';
                    const conf = (item.confidence || 'medium').toLowerCase();
                    const confClass = conf === 'high' ? 'conf-high' : (conf === 'medium' ? 'conf-medium' : 'conf-low');
                    const primary = (item.primary_track || 'unspecified').replace('_', ' ').toUpperCase();

                    html += `
                    <div style="background: var(--surface-card); border: 1px solid var(--border-color); border-radius: 10px; padding: 14px 18px; display: flex; justify-content: space-between; align-items: center; gap: 14px; flex-wrap: wrap;">
                        <div style="flex: 1; min-width: 260px;">
                            <div style="display: flex; align-items: center; gap: 10px; margin-bottom: 6px;">
                                <strong style="color: var(--text-primary); font-size: 14px;">#${item.id} • ${dateStr}</strong>
                                <span class="badge-confidence ${confClass}">${conf.toUpperCase()}</span>
                            </div>
                            <div style="font-size: 13px; color: var(--accent-primary); font-weight: 600; margin-bottom: 4px;">
                                Primary Track: ${primary}
                            </div>
                            <div style="font-size: 12px; color: var(--text-secondary); line-height: 1.4;">
                                ${item.summary || 'No summary'}
                            </div>
                        </div>
                        <div>
                            <button class="btn-secondary" style="font-size: 12px; padding: 6px 12px;" onclick="viewHistoricalStrategyDetail(${item.id})">
                                View Snapshot
                            </button>
                        </div>
                    </div>
                    `;
                });
                html += '</div>';
                listEl.innerHTML = html;
            } catch (err) {
                listEl.innerHTML = `<div style="text-align: center; padding: 30px; color: var(--accent-coral);">Failed to load history: ${err.message}</div>`;
            }
        }

        async function viewHistoricalStrategyDetail(id) {
            const listEl = document.getElementById('strategy-history-list');
            if (!listEl) return;
            listEl.innerHTML = '<div style="text-align: center; padding: 30px; color: var(--text-muted);">Loading snapshot details...</div>';
            try {
                const res = await fetch(`/api/market/career-strategy/${id}`);
                const data = await res.json();
                const record = data.analysis_record;
                if (!record) {
                    listEl.innerHTML = '<div style="text-align: center; padding: 30px; color: var(--accent-coral);">Record not found.</div>';
                    return;
                }
                const a = record.analysis || {};
                const rec = a.recommendation || {};
                const alloc = (a.application_strategy && a.application_strategy.allocation) || [];

                let allocStr = alloc.map(al => `${al.track}: ${al.recommended_percentage}%`).join(' • ');

                listEl.innerHTML = `
                <div style="margin-bottom: 16px;">
                    <button class="btn-secondary" style="font-size: 12px; padding: 6px 12px;" onclick="openStrategyHistoryModal()">
                        ← Back to History List
                    </button>
                </div>
                <div style="background: var(--surface-card); border: 1px solid var(--border-color); border-radius: 10px; padding: 18px 20px;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
                        <h4 style="font-size: 16px; color: var(--text-primary);">Strategic Snapshot #${record.id}</h4>
                        <span style="font-size: 12px; color: var(--text-muted);">${record.generated_at}</span>
                    </div>
                    <div style="margin-bottom: 12px;">
                        <div style="font-size: 12px; color: var(--text-muted); text-transform: uppercase;">Primary Track</div>
                        <div style="font-size: 15px; font-weight: 700; color: var(--accent-primary);">${rec.primary_track || 'N/A'} (${rec.confidence || 'medium'} confidence)</div>
                        <div style="font-size: 13px; color: var(--text-secondary); margin-top: 4px;">${rec.primary_track_rationale || ''}</div>
                    </div>
                    <div style="margin-bottom: 12px;">
                        <div style="font-size: 12px; color: var(--text-muted); text-transform: uppercase;">Secondary Track</div>
                        <div style="font-size: 14px; font-weight: 600; color: var(--text-primary);">${rec.secondary_track || 'None'}</div>
                        <div style="font-size: 13px; color: var(--text-secondary); margin-top: 4px;">${rec.secondary_track_rationale || ''}</div>
                    </div>
                    <div style="margin-bottom: 12px;">
                        <div style="font-size: 12px; color: var(--text-muted); text-transform: uppercase;">Application Allocation</div>
                        <div style="font-size: 13px; color: var(--accent-green); font-weight: 600; margin-top: 2px;">${allocStr || 'N/A'}</div>
                    </div>
                    <div style="margin-bottom: 12px;">
                        <div style="font-size: 12px; color: var(--text-muted); text-transform: uppercase;">What Changed</div>
                        <div style="font-size: 13px; color: var(--text-secondary); margin-top: 2px;">${(a.what_changed && a.what_changed.summary) || 'Initial baseline'}</div>
                    </div>
                </div>
                `;
            } catch (err) {
                listEl.innerHTML = `<div style="text-align: center; padding: 30px; color: var(--accent-coral);">Error: ${err.message}</div>`;
            }
        }

        function closeStrategyHistoryModal() {
            const modal = document.getElementById('strategy-history-modal');
            if (modal) modal.classList.remove('open');
        }

        function closeStrategyHistoryModalOnOverlay(e) {
            if (e.target.id === 'strategy-history-modal') {
                closeStrategyHistoryModal();
            }
        }

        function openManualAppModal() {
            const modal = document.getElementById('manual-app-modal');
            if (!modal) return;
            const form = document.getElementById('manual-app-form');
            if (form) form.reset();
            const dateInput = document.getElementById('manual-app-date');
            if (dateInput) {
                dateInput.value = new Date().toISOString().split('T')[0];
            }
            const errEl = document.getElementById('manual-app-error');
            if (errEl) {
                errEl.style.display = 'none';
                errEl.innerText = '';
            }
            modal.classList.add('open');
        }

        function closeManualAppModal() {
            const modal = document.getElementById('manual-app-modal');
            if (modal) modal.classList.remove('open');
        }

        function closeManualAppModalOnOverlay(e) {
            if (e.target.id === 'manual-app-modal') {
                closeManualAppModal();
            }
        }

        async function submitManualApplication(e) {
            e.preventDefault();
            const submitBtn = document.getElementById('manual-app-submit-btn');
            const errEl = document.getElementById('manual-app-error');
            if (errEl) {
                errEl.style.display = 'none';
                errEl.innerText = '';
            }

            const company = (document.getElementById('manual-app-company').value || '').trim();
            const title = (document.getElementById('manual-app-title').value || '').trim();
            const url = (document.getElementById('manual-app-url').value || '').trim();
            const location = (document.getElementById('manual-app-location').value || '').trim();
            const track = document.getElementById('manual-app-track').value || 'general';
            const appliedDate = document.getElementById('manual-app-date').value || new Date().toISOString().split('T')[0];
            const cvUsed = (document.getElementById('manual-app-cv').value || '').trim();
            const notes = (document.getElementById('manual-app-notes').value || '').trim();

            if (!company || !title || !url || !location) {
                if (errEl) {
                    errEl.innerText = 'Please fill out Company, Job Title, URL, and Location.';
                    errEl.style.display = 'block';
                }
                return;
            }

            if (submitBtn) {
                submitBtn.disabled = true;
                submitBtn.innerText = 'Adding...';
            }

            try {
                const res = await fetch('/api/applications/manual', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        company: company,
                        title: title,
                        url: url,
                        location: location,
                        track: track,
                        applied_date: appliedDate,
                        cv_used: cvUsed,
                        notes: notes,
                        status: 'applied'
                    })
                });

                const data = await res.json();
                if (!res.ok || !data.success) {
                    throw new Error(data.error || 'Failed to record manual application');
                }

                // Update ALL_PIPELINE_JOBS array
                const newJobObj = {
                    id: data.job_id,
                    company: company,
                    title: title,
                    location: location,
                    track: track,
                    priority: null,
                    score: null,
                    stage: data.status || 'applied',
                    applied_date: appliedDate,
                    url: url,
                    cv: cvUsed || 'General_CV',
                    letter: '',
                    notes: notes,
                    created_at: new Date().toISOString(),
                    origin: 'manual_entry',
                    manual_track: track,
                    cv_used: cvUsed
                };

                const existingIdx = ALL_PIPELINE_JOBS.findIndex(j => j.id === data.job_id);
                if (existingIdx >= 0) {
                    ALL_PIPELINE_JOBS[existingIdx] = { ...ALL_PIPELINE_JOBS[existingIdx], ...newJobObj };
                } else {
                    ALL_PIPELINE_JOBS.unshift(newJobObj);
                }

                if (data.summary) {
                    updateStageCountersFromSummary(data.summary);
                } else {
                    updatePipelineCounters();
                }

                closeManualAppModal();
                filterPipelineTable();
                showToast(`Application for "${title}" at ${company} recorded!`);
            } catch (err) {
                if (errEl) {
                    errEl.innerText = err.message || 'An error occurred while adding the application.';
                    errEl.style.display = 'block';
                }
            } finally {
                if (submitBtn) {
                    submitBtn.disabled = false;
                    submitBtn.innerText = 'Add to Pipeline';
                }
            }
        }

        // Company Registry (Layer 2) State
        let companyCurrentPage = 1;
        let companyPageSize = 40;
        let companySearchTimeout = null;
        const selectedCompanyIds = new Set();
        let currentPageCompanyIds = [];

        function onCompanySearchChange() {
            clearTimeout(companySearchTimeout);
            companySearchTimeout = setTimeout(() => {
                companyCurrentPage = 1;
                loadCompanies();
            }, 300);
        }

        function onCompanyFilterChange() {
            companyCurrentPage = 1;
            loadCompanies();
        }

        function prevCompanyPage() {
            if (companyCurrentPage > 1) {
                companyCurrentPage--;
                loadCompanies();
            }
        }

        function nextCompanyPage() {
            companyCurrentPage++;
            loadCompanies();
        }

        function toggleCompanySelection(cid, checked) {
            if (checked) {
                selectedCompanyIds.add(cid);
            } else {
                selectedCompanyIds.delete(cid);
            }
            updateSelectionUI();
        }

        function toggleSelectAllCompanies(checked) {
            currentPageCompanyIds.forEach(id => {
                if (checked) {
                    selectedCompanyIds.add(id);
                } else {
                    selectedCompanyIds.delete(id);
                }
            });
            document.querySelectorAll('.comp-row-checkbox').forEach(cb => {
                const id = parseInt(cb.getAttribute('data-id'), 10);
                cb.checked = selectedCompanyIds.has(id);
                const tr = cb.closest('tr');
                if (tr) {
                    tr.style.background = cb.checked ? 'rgba(37, 99, 235, 0.08)' : '';
                }
            });
            updateSelectionUI();
        }

        function clearCompanySelection() {
            selectedCompanyIds.clear();
            document.querySelectorAll('.comp-row-checkbox').forEach(cb => {
                cb.checked = false;
                const tr = cb.closest('tr');
                if (tr) {
                    tr.style.background = '';
                }
            });
            updateSelectionUI();
        }

        function updateSelectionUI() {
            const count = selectedCompanyIds.size;
            const countSpan = document.getElementById('comp-selected-count');
            if (countSpan) {
                countSpan.innerText = count + ' selected';
            }
            const actBtn = document.getElementById('btn-comp-activate-selected');
            if (actBtn) {
                actBtn.disabled = (count === 0);
            }
            const deactBtn = document.getElementById('btn-comp-deactivate-selected');
            if (deactBtn) {
                deactBtn.disabled = (count === 0);
            }
            const headerCb = document.getElementById('comp-select-all');
            if (headerCb) {
                if (currentPageCompanyIds.length > 0 && currentPageCompanyIds.every(id => selectedCompanyIds.has(id))) {
                    headerCb.checked = true;
                    headerCb.indeterminate = false;
                } else if (currentPageCompanyIds.some(id => selectedCompanyIds.has(id))) {
                    headerCb.checked = false;
                    headerCb.indeterminate = true;
                } else {
                    headerCb.checked = false;
                    headerCb.indeterminate = false;
                }
            }
        }

        function activateSelectedCompanies() {
            if (selectedCompanyIds.size === 0) return;
            const ids = Array.from(selectedCompanyIds);
            fetch('/api/companies/bulk-status', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ company_ids: ids, status: 'active_monitoring' })
            })
            .then(r => r.json())
            .then(data => {
                if (data.error) {
                    showToast('⚠️ ' + data.error);
                } else {
                    showToast((data.success ? '✓ ' : '⚠️ ') + (data.message || 'Status updated'));
                    if (data.activated_ids && data.activated_ids.length > 0) {
                        data.activated_ids.forEach(id => selectedCompanyIds.delete(id));
                    }
                }
                loadCompanies();
            })
            .catch(err => showToast('⚠️ Error: ' + err.message));
        }

        function deactivateSelectedCompanies() {
            if (selectedCompanyIds.size === 0) return;
            const ids = Array.from(selectedCompanyIds);
            fetch('/api/companies/bulk-status', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ company_ids: ids, status: 'paused' })
            })
            .then(r => r.json())
            .then(data => {
                if (data.error) {
                    showToast('⚠️ ' + data.error);
                } else {
                    showToast('✓ ' + (data.message || 'Selected companies deactivated'));
                    if (data.deactivated_ids && data.deactivated_ids.length > 0) {
                        data.deactivated_ids.forEach(id => selectedCompanyIds.delete(id));
                    }
                }
                loadCompanies();
            })
            .catch(err => showToast('⚠️ Error: ' + err.message));
        }

        function loadCompanies() {
            const tbody = document.getElementById('companies-table-body');
            if (!tbody) return;
            const status = document.getElementById('company-status-filter')?.value || '';
            const category = document.getElementById('company-category-filter')?.value || '';
            const country = document.getElementById('company-country-filter')?.value || '';
            const search = document.getElementById('company-search-input')?.value || '';

            const params = new URLSearchParams({
                page: companyCurrentPage,
                limit: companyPageSize,
            });
            if (status) params.append('status', status);
            if (category) params.append('category', category);
            if (country) params.append('country', country);
            if (search) params.append('search', search);

            tbody.innerHTML = '<tr><td colspan="9" style="text-align:center; padding:24px; color:var(--text-muted);">Fetching employers...</td></tr>';

            fetch('/api/companies?' + params.toString())
                .then(r => r.json())
                .then(data => {
                    renderCompaniesTable(data.companies || [], data.total || 0);
                    if (data.stats) {
                        updateCompanyMetrics(data.stats);
                    }
                })
                .catch(err => {
                    tbody.innerHTML = '<tr><td colspan="9" style="text-align:center; padding:24px; color:#ef4444;">Error loading companies: ' + err.message + '</td></tr>';
                });
        }

        function updateCompanyMetrics(stats) {
            const act = document.getElementById('card-comp-active');
            if (act) act.innerHTML = (stats.active_monitoring_count || 0) + ' <span style="font-size:14px; color:var(--text-muted); font-weight:400;">/ 40 Cap</span>';
            const cand = document.getElementById('card-comp-candidates');
            if (cand) cand.innerText = stats.candidates_count || 0;
            const rev = document.getElementById('card-comp-review');
            if (rev) rev.innerText = stats.manual_review_count || 0;
            const tot = document.getElementById('card-comp-total');
            if (tot) tot.innerText = stats.total_companies || 0;
            const badge = document.getElementById('badge-companies-count');
            if (badge) badge.innerText = stats.active_monitoring_count || 0;

            const warnBanner = document.getElementById('company-pool-warning');
            if (warnBanner) {
                const count = stats.active_monitoring_count || 0;
                if (count > 40) {
                    warnBanner.style.display = 'flex';
                    const countEl = document.getElementById('company-pool-warning-count');
                    if (countEl) countEl.innerText = count;
                    const diffEl = document.getElementById('company-pool-warning-diff');
                    if (diffEl) diffEl.innerText = (count - 40);
                } else {
                    warnBanner.style.display = 'none';
                }
            }
        }

        function renderCompaniesTable(companies, total) {
            const tbody = document.getElementById('companies-table-body');
            if (!tbody) return;
            if (!companies || companies.length === 0) {
                currentPageCompanyIds = [];
                tbody.innerHTML = '<tr><td colspan="9" style="text-align:center; padding:32px; color:var(--text-muted);">No companies matched your filters.</td></tr>';
                const pInfo = document.getElementById('company-page-info');
                if (pInfo) pInfo.innerText = 'Showing 0 of 0 employers (Page 1 of 1)';
                updateSelectionUI();
                return;
            }

            currentPageCompanyIds = companies.map(c => c.id);
            const totalPages = Math.ceil(total / companyPageSize) || 1;
            const startIdx = (companyCurrentPage - 1) * companyPageSize + 1;
            const endIdx = Math.min(total, companyCurrentPage * companyPageSize);
            const pInfo = document.getElementById('company-page-info');
            if (pInfo) pInfo.innerText = `Showing ${startIdx}–${endIdx} of ${total} employers (Page ${companyCurrentPage} of ${totalPages})`;
            const prevBtn = document.getElementById('btn-comp-prev');
            if (prevBtn) prevBtn.disabled = (companyCurrentPage <= 1);
            const nextBtn = document.getElementById('btn-comp-next');
            if (nextBtn) nextBtn.disabled = (endIdx >= total || companyCurrentPage >= totalPages);

            let html = '';
            companies.forEach(c => {
                let catBadge = '';
                if (c.qualification_category === 'A') catBadge = '<span class="stage-pill stage-interview">Cat A (Auto)</span>';
                else if (c.qualification_category === 'B') catBadge = '<span class="stage-pill stage-screening">Cat B (Review)</span>';
                else catBadge = '<span class="stage-pill stage-rejected">Cat C</span>';

                let statusBadge = '';
                if (c.monitoring_status === 'active_monitoring') statusBadge = '<span class="stage-pill stage-applied" style="background:rgba(16,185,129,0.2); color:#10b981; border:1px solid #10b981;">Active Monitoring</span>';
                else if (c.monitoring_status === 'monitoring_candidate' || c.monitoring_status === 'pending_activation') statusBadge = '<span class="stage-pill stage-screening" style="background:rgba(59,130,246,0.15); color:#60a5fa;">Pending Activation</span>';
                else if (c.monitoring_status === 'manual_review') statusBadge = '<span class="stage-pill stage-screening" style="background:rgba(245,158,11,0.15); color:#f59e0b;">Manual Review</span>';
                else if (c.monitoring_status === 'paused') statusBadge = '<span class="stage-pill" style="background:rgba(148,163,184,0.15); color:#94a3b8;">Paused</span>';
                else statusBadge = '<span class="stage-pill stage-rejected">Rejected</span>';

                let atsText = '<span style="color:var(--text-muted);">Unverified</span>';
                if (c.ats_provider && c.ats_identifier) {
                    atsText = `<span style="font-weight:600; color:#38bdf8;">${c.ats_provider}</span> <span style="font-size:11px; color:var(--text-muted);">(${c.ats_identifier})</span>`;
                }

                const isChecked = selectedCompanyIds.has(c.id);
                html += `
                    <tr style="border-bottom:1px solid var(--border-color); font-size:13px; ${isChecked ? 'background: rgba(37, 99, 235, 0.08);' : ''}">
                        <td style="padding:12px 14px; text-align:center;">
                            <input type="checkbox" class="comp-row-checkbox" data-id="${c.id}" onchange="toggleCompanySelection(${c.id}, this.checked)" ${isChecked ? 'checked' : ''} style="cursor: pointer;">
                        </td>
                        <td style="padding:12px 16px;">
                            <strong>${c.name}</strong>
                            ${c.career_page_url ? `<a href="${c.career_page_url}" target="_blank" style="margin-left:6px; font-size:12px; color:#38bdf8;">🔗</a>` : ''}
                        </td>
                        <td style="padding:12px 16px;">${c.primary_country}</td>
                        <td style="padding:12px 16px;">${catBadge}</td>
                        <td style="padding:12px 16px;">${statusBadge}</td>
                        <td style="padding:12px 16px; font-weight:700; color:#facc15;">${c.monitoring_priority}</td>
                        <td style="padding:12px 16px;">${atsText}</td>
                        <td style="padding:12px 16px; text-align:center;">${c.total_vacancies_found || 0}</td>
                        <td style="padding:12px 16px;">
                            <div style="display:flex; gap:6px;">
                                <button class="btn btn-secondary-sm" onclick="showCompanyEvidence(${c.id}, '${encodeURIComponent(c.name)}')">🔍 Evidence</button>
                                ${c.monitoring_status === 'active_monitoring' ?
                                    `<button class="btn btn-secondary-sm" onclick="changeCompanyStatus(${c.id}, 'paused')">⏸ Pause</button>` :
                                    `<button class="btn btn-secondary-sm" style="color:#10b981;" onclick="changeCompanyStatus(${c.id}, 'active_monitoring')">▶ Activate</button>`}
                            </div>
                        </td>
                    </tr>
                `;
            });
            tbody.innerHTML = html;
            updateSelectionUI();
        }

        function showCompanyEvidence(cid, compNameEncoded) {
            const compName = decodeURIComponent(compNameEncoded);
            document.getElementById('evidence-modal-title').innerText = 'Discovery Evidence: ' + compName;
            document.getElementById('evidence-modal-content').innerHTML = '<div style="text-align:center; padding:20px; color:var(--text-muted);">Loading evidence...</div>';
            document.getElementById('company-evidence-modal').classList.add('active');

            fetch('/api/companies/' + cid + '/evidence')
                .then(r => r.json())
                .then(data => {
                    const evList = data.evidence || [];
                    if (evList.length === 0) {
                        document.getElementById('evidence-modal-content').innerHTML = '<div style="padding:16px; color:var(--text-muted);">No evidence records linked.</div>';
                        return;
                    }
                    let evHtml = '<div style="display:flex; flex-direction:column; gap:12px;">';
                    evList.forEach(e => {
                        evHtml += `
                            <div style="background:rgba(30,41,59,0.7); border:1px solid var(--border-color); border-radius:8px; padding:12px 16px;">
                                <div style="display:flex; justify-content:space-between; align-items:flex-start; margin-bottom:6px;">
                                    <strong>${e.job_title || 'Unknown Vacancy'}</strong>
                                    <span class="stage-pill stage-applied" style="font-size:11px;">${e.trigger_type}</span>
                                </div>
                                <div style="font-size:12px; color:var(--text-secondary); margin-bottom:4px;">
                                    Country: ${e.job_country || 'N/A'} • Language Status: <strong style="color:${e.language_status==='compatible'?'#10b981':'#ef4444'};">${e.language_status || 'unknown'}</strong>
                                    ${e.relevance_score ? ` • Technical Relevance: ${e.relevance_score}/100` : ''}
                                </div>
                                ${e.rejection_reason ? `<div style="font-size:12px; color:var(--text-muted); font-style:italic; background:rgba(0,0,0,0.2); padding:6px 10px; border-radius:4px; margin-top:6px;">Mismatch Details: ${e.rejection_reason}</div>` : ''}
                            </div>
                        `;
                    });
                    evHtml += '</div>';
                    document.getElementById('evidence-modal-content').innerHTML = evHtml;
                })
                .catch(err => {
                    document.getElementById('evidence-modal-content').innerHTML = '<div style="color:#ef4444;">Failed to load evidence: ' + err.message + '</div>';
                });
        }

        function closeEvidenceModal() {
            document.getElementById('company-evidence-modal').classList.remove('active');
        }

        function closeEvidenceModalOnOverlay(e) {
            if (e.target.id === 'company-evidence-modal') closeEvidenceModal();
        }

        function changeCompanyStatus(cid, newStatus) {
            fetch('/api/companies/' + cid + '/status', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ status: newStatus })
            })
            .then(r => r.json())
            .then(data => {
                if (data.success) {
                    showToast('✓ Employer status updated to ' + newStatus);
                    loadCompanies();
                } else {
                    showToast('⚠️ ' + (data.error || 'Failed to update'));
                }
            })
            .catch(err => showToast('⚠️ ' + err.message));
        }

        // ==========================================
        // Layer 2 Live Progress Modal & SSE Execution
        // ==========================================
        let layer2RunEventSource = null;
        let isLayer2Running = false;

        function openLayer2RunModal() {
            const modal = document.getElementById('layer2-run-modal');
            if (!modal) return;

            document.getElementById('l2-run-progress-view').style.display = 'block';
            document.getElementById('l2-run-complete-view').style.display = 'none';

            // Reset checklist
            for (let i = 1; i <= 4; i++) {
                const it = document.getElementById('chk-l2-step-' + i);
                if (it) {
                    it.className = 'run-check-item';
                    const icon = it.querySelector('.check-icon');
                    if (icon) icon.innerText = '○';
                }
            }
            const step1 = document.getElementById('chk-l2-step-1');
            if (step1) {
                step1.classList.add('active');
                const ic = step1.querySelector('.check-icon');
                if (ic) ic.innerText = '●';
            }

            const fillEl = document.getElementById('l2-master-fill');
            if (fillEl) fillEl.style.width = '5%';
            const pctEl = document.getElementById('l2-master-pct');
            if (pctEl) pctEl.innerText = '5%';
            const titleEl = document.getElementById('l2-current-stage-title');
            if (titleEl) titleEl.innerText = 'Selecting active companies from persistent registry...';
            const calloutEl = document.getElementById('l2-live-callout');
            if (calloutEl) calloutEl.innerText = 'Current: Initializing Layer 2 monitoring session...';

            document.getElementById('l2-badge-active').innerText = 'Active: ... / 40';
            document.getElementById('l2-badge-monitorable').innerText = 'Monitorable: ...';
            document.getElementById('l2-badge-monitoring').innerText = 'Monitoring: ...';
            document.getElementById('l2-badge-pending').innerText = 'Pending: ...';
            document.getElementById('l2-badge-unmonitorable').innerText = 'Unmonitorable: ...';

            document.getElementById('l2-curr-comp-name').innerText = '—';
            document.getElementById('l2-curr-comp-country').innerText = '—';
            document.getElementById('l2-curr-comp-ats').innerText = '—';
            document.getElementById('l2-curr-comp-lookback').innerText = '—';
            document.getElementById('l2-stat-comp-progress').innerText = 'Waiting...';

            document.getElementById('l2-curr-fetched').innerText = 'Fetched: —';
            document.getElementById('l2-curr-new').innerText = 'New: —';
            document.getElementById('l2-curr-dupes').innerText = 'Duplicates: —';
            document.getElementById('l2-curr-filtered').innerText = 'Filtered: —';
            document.getElementById('l2-curr-errors').innerText = 'Errors: —';

            document.getElementById('l2-tot-monitored').innerText = '0 / 0';
            document.getElementById('l2-tot-fetched').innerText = '0';
            document.getElementById('l2-tot-saved').innerText = '0';
            document.getElementById('l2-tot-dupes').innerText = '0';
            document.getElementById('l2-tot-errors').innerText = '0';

            document.getElementById('l2-companies-live-list').innerHTML = '<div style="color: #64748b; font-size: 12px;">Selecting companies from registry...</div>';

            modal.style.display = 'flex';
        }

        function closeLayer2RunModal() {
            const modal = document.getElementById('layer2-run-modal');
            if (modal) modal.style.display = 'none';
            if (layer2RunEventSource) {
                layer2RunEventSource.close();
                layer2RunEventSource = null;
            }
            const btn = document.getElementById('btn-run-layer2');
            if (btn) {
                btn.disabled = false;
                btn.innerText = '▶ Run Layer 2 Monitoring Now';
            }
            isLayer2Running = false;
            window.location.reload();
        }

        function triggerLayer2Run() {
            if (isLayer2Running) {
                showToast('⚠️ Layer 2 monitoring is already in progress.');
                return;
            }

            const btn = document.getElementById('btn-run-layer2');
            if (btn) {
                btn.disabled = true;
                btn.innerText = '⏳ Monitoring in Progress...';
            }

            isLayer2Running = true;
            openLayer2RunModal();

            if (layer2RunEventSource) {
                layer2RunEventSource.close();
            }

            layer2RunEventSource = new EventSource('/api/companies/run-layer2-stream');

            layer2RunEventSource.onmessage = function(e) {
                try {
                    const data = JSON.parse(e.data);
                    handleLayer2Step(data);
                } catch(err) {
                    console.error('Error parsing Layer 2 SSE message:', err, e.data);
                }
            };

            layer2RunEventSource.onerror = function(err) {
                console.error('Layer 2 EventSource error:', err);
                if (!isLayer2Running) {
                    if (layer2RunEventSource) {
                        layer2RunEventSource.close();
                        layer2RunEventSource = null;
                    }
                }
            };
        }

        function handleLayer2Step(data) {
            if (data.status === 'already_running') {
                showToast('⚠️ ' + (data.callout || 'Layer 2 monitoring is already in progress.'));
                const modal = document.getElementById('layer2-run-modal');
                if (modal) modal.style.display = 'none';
                if (layer2RunEventSource) {
                    layer2RunEventSource.close();
                    layer2RunEventSource = null;
                }
                isLayer2Running = false;
                const btn = document.getElementById('btn-run-layer2');
                if (btn) {
                    btn.disabled = false;
                    btn.innerText = '▶ Run Layer 2 Monitoring Now';
                }
                return;
            }

            // Stage 1: Company Selection
            if (data.stage === 'company_selection') {
                const s1 = document.getElementById('chk-l2-step-1');
                if (s1) {
                    s1.className = 'run-check-item done';
                    s1.querySelector('.check-icon').innerText = '✓';
                }
                const s2 = document.getElementById('chk-l2-step-2');
                if (s2) {
                    s2.className = 'run-check-item active';
                    s2.querySelector('.check-icon').innerText = '●';
                }

                document.getElementById('l2-master-fill').style.width = '15%';
                document.getElementById('l2-master-pct').innerText = '15%';
                document.getElementById('l2-current-stage-title').innerText = 'Phase 2: Querying employer sources (Direct ATS & Public Search)...';
                const monCount = data.monitoring_this_run || data.selected_count || 0;
                const unmonCount = data.unmonitorable_count || data.blocked_count || 0;
                const pendCount = data.pending_activation_count || 0;
                document.getElementById('l2-live-callout').innerText = 'Monitoring ' + monCount + ' active employers (' + unmonCount + ' unmonitorable, ' + pendCount + ' pending activation)';

                document.getElementById('l2-badge-active').innerText = 'Active: ' + (data.active_count || 0) + ' / ' + (data.max_active_pool || 40);
                document.getElementById('l2-badge-monitorable').innerText = 'Monitorable: ' + (data.monitorable_count ?? data.eligible_count ?? 0);
                document.getElementById('l2-badge-monitoring').innerText = 'Monitoring: ' + monCount;
                document.getElementById('l2-badge-pending').innerText = 'Pending activation: ' + pendCount;
                document.getElementById('l2-badge-unmonitorable').innerText = 'Unmonitorable: ' + unmonCount;

                document.getElementById('l2-tot-monitored').innerText = '0 / ' + monCount;
                document.getElementById('l2-stat-comp-count').innerText = '0 / ' + monCount;

                // Build initial list
                let listHtml = '';
                const selected = data.selected_companies || [];
                selected.forEach((c, idx) => {
                    const safeSlug = 'l2-row-' + idx;
                    const methodBadge = c.method === 'public_company_search' ? 'PUBLIC SEARCH' : ((c.ats || 'ATS').toUpperCase());
                    const badgeColor = c.method === 'public_company_search' ? '#38bdf8' : '#34d399';
                    listHtml += `<div id="${safeSlug}" class="l2-comp-row" style="display: flex; justify-content: space-between; align-items: center; padding: 6px 10px; background: #1e293b; border-radius: 6px; font-size: 12px;">
                        <span style="color: #94a3b8;"><span class="l2-row-icon" style="color: #94a3b8;">○</span> <strong style="color: #f1f5f9;">${c.name}</strong> <span style="color: ${badgeColor}; font-size: 11px;">[${methodBadge}]</span> <span style="color: #64748b;">(${c.country})</span></span>
                        <span class="l2-row-stats" style="color: #64748b; font-family: monospace;">queued</span>
                    </div>`;
                });

                const blocked = data.blocked_companies || [];
                blocked.forEach((b) => {
                    listHtml += `<div class="l2-comp-row" style="display: flex; justify-content: space-between; align-items: center; padding: 6px 10px; background: rgba(239,68,68,0.06); border: 1px solid rgba(239,68,68,0.2); border-radius: 6px; font-size: 12px;">
                        <span style="color: #fca5a5;"><span style="color: #f87171; font-weight: bold;">⊘</span> <strong>${b.name}</strong></span>
                        <span style="color: #fca5a5; font-size: 11px;">${b.reason}</span>
                    </div>`;
                });

                document.getElementById('l2-companies-live-list').innerHTML = listHtml;
            }

            // Stage 2: Company Monitoring (per company events)
            if (data.stage === 'company_monitoring') {
                const s1 = document.getElementById('chk-l2-step-1');
                if (s1) {
                    s1.className = 'run-check-item done';
                    s1.querySelector('.check-icon').innerText = '✓';
                }
                const s2 = document.getElementById('chk-l2-step-2');
                if (s2) {
                    s2.className = 'run-check-item active';
                    s2.querySelector('.check-icon').innerText = '●';
                }

                const pct = 15 + Math.min(65, Math.floor(((data.company_index - (data.substage === 'fetching' ? 0.5 : 0)) / Math.max(1, data.company_total)) * 65));
                document.getElementById('l2-master-fill').style.width = pct + '%';
                document.getElementById('l2-master-pct').innerText = pct + '%';

                document.getElementById('l2-curr-comp-name').innerText = data.company || '—';
                document.getElementById('l2-curr-comp-country').innerText = data.country || '—';
                const methodDisplay = data.monitoring_method === 'public_company_search' ? 'PUBLIC SEARCH' : (data.ats_provider || '—').toUpperCase();
                document.getElementById('l2-curr-comp-ats').innerText = methodDisplay;
                document.getElementById('l2-curr-comp-lookback').innerText = (data.lookback_days || 30) + ' days';
                document.getElementById('l2-stat-comp-progress').innerText = '[' + data.company_index + '/' + data.company_total + ']';

                document.getElementById('l2-curr-fetched').innerText = 'Fetched: ' + (data.fetched || 0);
                document.getElementById('l2-curr-new').innerText = 'New: ' + (data.saved || 0);
                document.getElementById('l2-curr-dupes').innerText = 'Duplicates: ' + (data.duplicates || 0);
                document.getElementById('l2-curr-filtered').innerText = 'Filtered: ' + (data.filtered || 0);
                document.getElementById('l2-curr-errors').innerText = 'Errors: ' + (data.errors || 0);

                if (data.substage === 'fetching') {
                    document.getElementById('l2-live-callout').innerText = 'Querying [' + data.company_index + '/' + data.company_total + ']: ' + data.company + ' (' + (data.ats_provider || '').toUpperCase() + ') — Requesting vacancies...';
                } else if (data.substage === 'completed') {
                    document.getElementById('l2-live-callout').innerText = 'Monitored [' + data.company_index + '/' + data.company_total + ']: ' + data.company + ' — ' + (data.fetched || 0) + ' fetched, ' + (data.saved || 0) + ' new, ' + (data.duplicates || 0) + ' duplicates';
                } else if (data.substage === 'error') {
                    document.getElementById('l2-live-callout').innerText = '⚠️ Error on [' + data.company_index + '/' + data.company_total + ']: ' + data.company + ' — ' + (data.error || 'Failed');
                }

                // Update company item in list
                const rowIdx = (data.company_index || 1) - 1;
                const rowEl = document.getElementById('l2-row-' + rowIdx);
                if (rowEl) {
                    const iconEl = rowEl.querySelector('.l2-row-icon');
                    const statsEl = rowEl.querySelector('.l2-row-stats');
                    if (data.substage === 'fetching') {
                        if (iconEl) { iconEl.innerText = '●'; iconEl.style.color = '#38bdf8'; }
                        if (statsEl) { statsEl.innerText = 'fetching vacancies...'; statsEl.style.color = '#38bdf8'; }
                        rowEl.style.background = 'rgba(56, 189, 248, 0.08)';
                    } else if (data.substage === 'completed') {
                        if (iconEl) { iconEl.innerText = '✓'; iconEl.style.color = '#34d399'; }
                        if (statsEl) {
                            statsEl.innerText = (data.fetched || 0) + ' fetched · ' + (data.saved || 0) + ' new · ' + (data.duplicates || 0) + ' dup';
                            statsEl.style.color = (data.saved > 0) ? '#34d399' : '#94a3b8';
                        }
                        rowEl.style.background = '#1e293b';
                    } else if (data.substage === 'error') {
                        if (iconEl) { iconEl.innerText = '⚠'; iconEl.style.color = '#f87171'; }
                        if (statsEl) { statsEl.innerText = 'failed: ' + (data.error || 'error'); statsEl.style.color = '#f87171'; }
                        rowEl.style.background = 'rgba(239, 68, 68, 0.08)';
                    }
                }

                // Running Totals
                document.getElementById('l2-tot-monitored').innerText = data.company_index + ' / ' + data.company_total;
                document.getElementById('l2-stat-comp-count').innerText = data.company_index + ' / ' + data.company_total;
                if (data.total_saved !== undefined) {
                    document.getElementById('l2-tot-saved').innerText = data.total_saved;
                }
            }

            // Stage 3: Job Processing (AI Pipeline for newly discovered jobs)
            if (data.stage === 'job_processing') {
                const s2 = document.getElementById('chk-l2-step-2');
                if (s2) {
                    s2.className = 'run-check-item done';
                    s2.querySelector('.check-icon').innerText = '✓';
                }
                const s3 = document.getElementById('chk-l2-step-3');
                if (s3) {
                    s3.className = 'run-check-item active';
                    s3.querySelector('.check-icon').innerText = '●';
                }
                document.getElementById('l2-master-fill').style.width = '88%';
                document.getElementById('l2-master-pct').innerText = '88%';
                document.getElementById('l2-current-stage-title').innerText = 'Phase 3: AI Screening & Evaluation on New Vacancies...';
                document.getElementById('l2-live-callout').innerText = 'Phase 3: AI screening [' + data.current + '/' + data.total + ']: ' + (data.job_title || '') + ' at ' + (data.company || '');
            }

            // Stage 4: Completion
            if (data.status === 'completed') {
                for (let i = 1; i <= 4; i++) {
                    const it = document.getElementById('chk-l2-step-' + i);
                    if (it) {
                        it.className = 'run-check-item done';
                        const icon = it.querySelector('.check-icon');
                        if (icon) icon.innerText = '✓';
                    }
                }
                document.getElementById('l2-master-fill').style.width = '100%';
                document.getElementById('l2-master-pct').innerText = '100%';

                document.getElementById('l2-comp-monitored').innerText = data.companies_monitored || 0;
                document.getElementById('l2-comp-fetched').innerText = data.jobs_fetched || 0;
                document.getElementById('l2-comp-new').innerText = data.new_jobs || 0;
                document.getElementById('l2-comp-dupes').innerText = data.duplicates || 0;
                document.getElementById('l2-comp-errors').innerText = data.companies_failed || 0;

                const detailMsg = 'Monitored ' + (data.companies_monitored || 0) + ' active employers. ' + (data.new_jobs || 0) + ' new vacancies saved, ' + (data.duplicates || 0) + ' duplicates verified, ' + (data.companies_failed || 0) + ' failed requests.';
                document.getElementById('l2-comp-detail-callout').innerText = detailMsg;

                // Populate multi-stage final summary metrics
                const elAc = document.getElementById('l2-comp-c-active');
                if (elAc) elAc.innerText = (data.active_count || 0) + ' / ' + (data.max_active_pool || 40);
                const elMon = document.getElementById('l2-comp-c-monitored');
                if (elMon) elMon.innerText = data.companies_monitored || 0;
                const elPend = document.getElementById('l2-comp-c-pending');
                if (elPend) elPend.innerText = data.pending_activation_count || 0;
                const elUnmon = document.getElementById('l2-comp-c-unmonitorable');
                if (elUnmon) elUnmon.innerText = data.unmonitorable_count || 0;

                const elF = document.getElementById('l2-comp-v-fetched');
                if (elF) elF.innerText = data.jobs_fetched || 0;
                const elS = document.getElementById('l2-comp-v-saved');
                if (elS) elS.innerText = data.new_jobs || 0;
                const elD = document.getElementById('l2-comp-v-dupes');
                if (elD) elD.innerText = data.duplicates || 0;
                const elFa = document.getElementById('l2-comp-v-failed');
                if (elFa) elFa.innerText = data.companies_failed || 0;

                const elS1e = document.getElementById('l2-comp-s1-eval');
                if (elS1e) elS1e.innerText = data.stage1_evaluated || 0;
                const elS1p = document.getElementById('l2-comp-s1-pass');
                if (elS1p) elS1p.innerText = data.stage1_passed || 0;
                const elS1sv = document.getElementById('l2-comp-s1-source-verif');
                if (elS1sv) elS1sv.innerText = data.stage1_source_verification || (data.funnel && data.funnel.stage1 ? data.funnel.stage1.source_verification : 0) || 0;
                const elS1r = document.getElementById('l2-comp-s1-rej');
                if (elS1r) elS1r.innerText = data.stage1_rejected || 0;

                const elS2in = document.getElementById('l2-comp-s2-input');
                if (elS2in) elS2in.innerText = data.stage2_input !== undefined ? data.stage2_input : (data.funnel && data.funnel.stage2 ? data.funnel.stage2.input : (data.stage1_passed || 0));
                const elS2e = document.getElementById('l2-comp-s2-eval');
                if (elS2e) elS2e.innerText = data.stage2_evaluated || 0;
                const elS2p = document.getElementById('l2-comp-s2-pass');
                if (elS2p) elS2p.innerText = data.stage2_sent_to_stage3 !== undefined ? data.stage2_sent_to_stage3 : (data.stage2_passed || 0);
                const elS2rv = document.getElementById('l2-comp-s2-review');
                if (elS2rv) elS2rv.innerText = data.stage2_manual_candidate_check !== undefined ? data.stage2_manual_candidate_check : (data.funnel && data.funnel.stage2 ? data.funnel.stage2.manual_candidate_check : 0);
                const elS2sv = document.getElementById('l2-comp-s2-source-verif');
                if (elS2sv) elS2sv.innerText = data.stage2_source_verification || (data.funnel && data.funnel.stage2 ? data.funnel.stage2.source_verification : 0) || 0;
                const elS2r = document.getElementById('l2-comp-s2-rej');
                if (elS2r) elS2r.innerText = data.stage2_rejected || 0;

                const elS3e = document.getElementById('l2-comp-s3-eval');
                if (elS3e) elS3e.innerText = data.stage3_entered || 0;
                const elS3a = document.getElementById('l2-comp-s3-action');
                if (elS3a) elS3a.innerText = data.stage3_approved !== undefined ? data.stage3_approved : (data.stage3_action_plan || 0);
                const elS3rv = document.getElementById('l2-comp-s3-review');
                if (elS3rv) elS3rv.innerText = data.stage3_needs_review || 0;
                const elS3r = document.getElementById('l2-comp-s3-rej');
                if (elS3r) elS3r.innerText = data.stage3_rejected || 0;

                const l2ClGen = data.cover_letters_generated !== undefined ? data.cover_letters_generated : 0;
                const l2ClPend = data.cover_letters_pending !== undefined ? data.cover_letters_pending : 0;
                const elS3l = document.getElementById('l2-comp-s3-letters');
                if (elS3l) elS3l.innerText = `${l2ClGen} Gen · ${l2ClPend} Pend`;

                const l2S1ReasonsBox = document.getElementById('l2-comp-s1-reasons-box');
                const l2S1ReasonsList = document.getElementById('l2-comp-s1-reasons-list');
                const l2S1Reasons = data.stage1_rejection_reasons || (data.funnel && data.funnel.stage1 ? data.funnel.stage1.rejection_reasons : {}) || {};
                const l2S1ReasonEntries = Object.entries(l2S1Reasons);
                if (l2S1ReasonsBox && l2S1ReasonsList) {
                    if (l2S1ReasonEntries.length > 0) {
                        l2S1ReasonsBox.style.display = 'block';
                        l2S1ReasonsList.innerHTML = l2S1ReasonEntries.map(([r, c]) => `
                            <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid rgba(255,255,255,0.06); padding: 3px 0;">
                                <span>${escapeHtml(r)}</span>
                                <span style="background: rgba(239,68,68,0.25); color: #fca5a5; font-weight: 700; padding: 1px 7px; border-radius: 10px; font-size: 11px;">${c}</span>
                            </div>
                        `).join('');
                    } else {
                        l2S1ReasonsBox.style.display = 'none';
                    }
                }

                const l2ReasonsBox = document.getElementById('l2-comp-s3-reasons-box');
                const l2ReasonsList = document.getElementById('l2-comp-s3-reasons-list');
                const l2Reasons = data.stage3_rejection_reasons || {};
                const l2ReasonEntries = Object.entries(l2Reasons);
                if (l2ReasonsBox && l2ReasonsList) {
                    if ((data.stage3_rejected || 0) > 0 && l2ReasonEntries.length > 0) {
                        l2ReasonsBox.style.display = 'block';
                        l2ReasonsList.innerHTML = l2ReasonEntries.map(([r, c]) => `
                            <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid rgba(255,255,255,0.06); padding: 3px 0;">
                                <span>${escapeHtml(r)}</span>
                                <span style="background: rgba(239,68,68,0.25); color: #fca5a5; font-weight: 700; padding: 1px 7px; border-radius: 10px; font-size: 11px;">${c}</span>
                            </div>
                        `).join('');
                    } else {
                        l2ReasonsBox.style.display = 'none';
                    }
                }

                const l2FunnelBody = document.getElementById('l2-comp-funnel-loss-body');
                if (l2FunnelBody) {
                    const l2Saved = data.new_jobs || 0;
                    const l2S1e = data.stage1_evaluated || 0;
                    const l2S1p = data.stage1_passed || 0;
                    const l2S1r = data.stage1_rejected || 0;
                    const l2S1sv = data.stage1_source_verification || (data.funnel && data.funnel.stage1 ? data.funnel.stage1.source_verification : 0) || 0;
                    const l2S2in = data.stage2_input !== undefined ? data.stage2_input : (data.funnel && data.funnel.stage2 ? data.funnel.stage2.input : l2S1p);
                    const l2S2e = data.stage2_evaluated || 0;
                    const l2S2p = data.stage2_sent_to_stage3 !== undefined ? data.stage2_sent_to_stage3 : (data.stage2_passed || 0);
                    const l2S2rv = data.stage2_manual_candidate_check !== undefined ? data.stage2_manual_candidate_check : (data.funnel && data.funnel.stage2 ? data.funnel.stage2.manual_candidate_check : 0);
                    const l2S2sv = data.stage2_source_verification || (data.funnel && data.funnel.stage2 ? data.funnel.stage2.source_verification : 0) || 0;
                    const l2S2r = data.stage2_rejected || 0;
                    const l2S3e = data.stage3_entered || 0;
                    const l2S3a = data.stage3_approved !== undefined ? data.stage3_approved : (data.stage3_action_plan || 0);
                    const l2S3rv = data.stage3_needs_review !== undefined ? data.stage3_needs_review : (data.stage3_manual_check || 0);
                    const l2S3r = data.stage3_rejected || 0;
                    l2FunnelBody.innerText = `${l2Saved} new company-monitoring jobs
  ↓
${l2S1e} Stage 1 evaluated
  ↓
${l2S1p} Stage 1 → Stage 2
${l2S1r} Stage 1 rejected
${l2S1sv} source verification
  ↓
${l2S2in} Stage 2 input (${l2S2e} evaluated)
  ↓
${l2S2p} Stage 3 entered
${l2S2rv} manual candidate check
${l2S2sv} source verification
${l2S2r} Stage 2 rejected
  ↓
${l2S3a} action plan (approved)
${l2S3rv} manual candidate check
${l2S3r} Stage 3 rejected`;
                }

                document.getElementById('l2-run-progress-view').style.display = 'none';
                document.getElementById('l2-run-complete-view').style.display = 'block';

                if (layer2RunEventSource) {
                    layer2RunEventSource.close();
                    layer2RunEventSource = null;
                }
                isLayer2Running = false;
                const btn = document.getElementById('btn-run-layer2');
                if (btn) {
                    btn.disabled = false;
                    btn.innerText = '▶ Run Layer 2 Monitoring Now';
                }
                showToast('✓ Layer 2 Company Monitoring complete!');
            }
        }

        function openManualCompanyModal() {
            document.getElementById('manual-company-modal').classList.add('active');
        }

        function closeManualCompanyModal() {
            document.getElementById('manual-company-modal').classList.remove('active');
        }

        function closeManualCompanyModalOnOverlay(e) {
            if (e.target.id === 'manual-company-modal') closeManualCompanyModal();
        }

        function submitManualCompany() {
            const name = document.getElementById('man-comp-name').value.trim();
            if (!name) {
                showToast('⚠️ Employer name is required');
                return;
            }
            const country = document.getElementById('man-comp-country').value;
            const ats = document.getElementById('man-comp-ats').value;
            const token = document.getElementById('man-comp-token').value.trim();
            const priority = parseInt(document.getElementById('man-comp-priority').value) || 80;
            const url = document.getElementById('man-comp-url').value.trim();

            fetch('/api/companies/manual', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    name: name,
                    country: country,
                    ats_provider: ats || null,
                    ats_identifier: token || null,
                    career_page_url: url || null,
                    priority: priority,
                })
            })
            .then(r => r.json())
            .then(data => {
                if (data.success) {
                    showToast('✓ Employer registered successfully');
                    closeManualCompanyModal();
                    loadCompanies();
                } else {
                    showToast('⚠️ ' + (data.error || 'Failed to add employer'));
                }
            })
            .catch(err => showToast('⚠️ ' + err.message));
        }

        function showToast(msg) {
            const toast = document.getElementById('toast');
            toast.innerText = msg;
            toast.classList.add('show');
            setTimeout(() => toast.classList.remove('show'), 3500);
        }

        // Initial setup on DOM ready
        window.addEventListener('DOMContentLoaded', () => {
            renderPipelineTable();
            renderDatabaseTable();
            const savedNavTab = localStorage.getItem('active_nav_tab');
            if (savedNavTab) {
                switchNavTab(savedNavTab);
            }
            document.querySelectorAll('#action-jobs-container .job-card').forEach(card => {
                const jid = card.id.replace('card-', '');
                if (localStorage.getItem(`app_status_${jid}`) === 'applied') {
                    card.style.display = 'none';
                }
            });
        });
    