# Orders #30 and #31 — implementation and acceptance baseline

This is the first-pass delivery contract. Existing intelligence, research, factory, and digital-product store modules remain untouched except for the security and CLI fixes in this branch.

## Order #30 — One-person shop AI assistant

### Required journey
1. Owner creates a shop using no more than three natural-language sentences.
2. System drafts shop name, category, description, contact details, products/services, hours, delivery/pickup policy, and FAQ.
3. Owner reviews uncertain fields; no invented prices, stock, or policies.
4. A mobile-friendly public shop page is published with QR code/share URL.
5. Customer asks shop-specific questions; grounded answers use shop data. Unknown or sensitive questions are handed to a human.

### Acceptance gates
- [ ] Three-sentence setup; publishable shop within 10 minutes.
- [ ] Five independently accessible sample shops.
- [ ] Tenant/shop data isolation at API and database levels.
- [ ] Product/service facts grounded in owner-provided data.
- [ ] Unknown price, inventory, delivery, refund, and policy questions are not guessed.
- [ ] Human handoff is visible and records question/context.
- [ ] QR code opens the correct public shop on mobile.
- [ ] Responsive page, clear contact CTA, and owner editing flow.

Sample shops: 阿兰手作饰品、老武汉味道小吃、木木陶舍陶艺、花间集鲜花、城市记忆文创。 All sample records must be labeled demonstration data.

## Order #31 — Enterprise AI diagnosis report

### Required journey
1. User completes a guided questionnaire of at most 10 core questions.
2. Conditional follow-ups keep total user inputs within the agreed limit.
3. System produces company profile/current state, bottlenecks, three prioritized implementable Agent proposals, implementation steps, prerequisites, risks, delivery estimates, and a price range with transparent assumptions.
4. User previews and downloads a PDF report.

### Acceptance gates
- [ ] Questionnaire has no more than 10 core questions.
- [ ] End-to-end report generation completes within 20 minutes under test conditions.
- [ ] Three proposals are specific to the submitted company context.
- [ ] Each proposal names workflow, trigger, inputs, outputs, integrations, human approval, exception handling, and measurable acceptance criteria.
- [ ] Schedule and price ranges show labor assumptions, reference rates, model/infrastructure costs, integration scope, exclusions, and uncertainty.
- [ ] No guaranteed ROI, revenue uplift, or unsupported savings claims.
- [ ] PDF is downloadable and readable.
- [ ] Three sample reports are available and explicitly labeled simulated.

Demonstration scenarios: trading company (sales inquiry triage/order intake); restaurant group (store operations/membership service); small manufacturer (internal knowledge retrieval/production exception reporting).

## Shared engineering rules
- Keep the two order modules independent; share only stable infrastructure.
- Reuse existing database/LLM utilities where suitable; do not move legacy modules.
- Mark all sample/demo data explicitly.
- Never fabricate business facts, prices, inventory, integrations, customer outcomes, or ROI.
- Do not mark a gate passed until automated tests and a recorded end-to-end run support it.
- Preserve main; propose changes from branch contest/orders-30-31-first-pass.
