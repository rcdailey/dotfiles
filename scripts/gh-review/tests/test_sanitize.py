import textwrap
import unittest

from gh_review._sanitize import sanitize_bot_body

# Shape of a CodeRabbit quiet-mode review body: findings that were not posted inline live in
# collapsed groups next to boilerplate blocks.
QUIET_REVIEW = textwrap.dedent("""\
    > [!NOTE]
    > Quiet mode is enabled, so only the most important comments were posted inline.

    <details>
    <summary>🟡 Other comments: 1</summary><blockquote>

    <details>
    <summary>db/V1.420__views.sql: 1</summary><blockquote>

    `21-24`: **🟡 Minor**

    **Preserve legacy partner domains in the reporting view.**

    <details>
    <summary>Suggested fix</summary>

    ```diff
    +SELECT domain FROM public.partner_email_domains;
    ```

    </details>

    <details>
    <summary>🤖 Prompt for AI Agents</summary>

    Review comment at db/V1.420__views.sql
    </details>

    </blockquote></details>

    </blockquote></details>

    <details>
    <summary>🤖 Prompt to fix review comments</summary>

    Other comments: duplicated agent prompt
    </details>

    <details>
    <summary>ℹ️ Review info</summary>

    <details>
    <summary>📒 Files selected for processing: 4</summary>

    * `libs/shared/database/db.config.ts`
    </details>
    </details>
    """)

# Shape of a CodeRabbit outside-diff finding: one collapsed block per finding inside a caution
# callout, its summary ending with the file location.
OUTSIDE_DIFF_REVIEW = textwrap.dedent("""\
    > [!CAUTION]
    > Some comments are outside the diff and can't be posted inline due to GitHub limitations.
    >
    > **⚠️ Outside diff range comments (1)**
    >
    > <details>
    > <summary><strong>🟠 Major</strong> · Fix guard. · <code>guard.sh:4-9</code></summary><blockquote>
    >
    > **Match flagged and admin commands in Cursor.**
    >
    > <details>
    > <summary>🤖 Prompt for AI Agents</summary>
    >
    > Review comment at guard.sh
    > </details>
    >
    > </blockquote></details>

    <details>
    <summary>🤖 Prompt to fix review comments</summary>

    Outside diff comments: duplicated agent prompt
    </details>
    """)

# Shape of a CodeRabbit review body grouping findings by severity: each group's summary is a
# severity badge image whose alt text names the severity, followed by the finding count.
SEVERITY_GROUPED_REVIEW = textwrap.dedent("""\
    ## Actionable comments

    <details>
    <summary><sub><picture><source srcset="major-dark.svg" /><img alt="Major" src="major.svg" />\
    </picture></sub> 1</summary>
    <br>

    <dl><dd>
    <ol>
    <li><!-- actionable-inline:b166 --><a href="#discussion_r1">Do not dismiss backfill gaps.</a></li>
    </ol>
    </dd></dl>
    </details>

    <details>
    <summary><sub><picture><img width="72" alt="Minor" src="minor.svg" /></picture></sub> 2</summary>
    <br>

    <dl><dd>
    <ol>
    <li><div><strong>Make the run prefix unique per execution.</strong></div>
    <div><code>docs/run.md</code>, lines <code>12–13</code> · <strong>Quick win</strong></div>
    <ul>
    <li>Two scripts started in the same second get the same RUN value.</li>
    </ul>

    <!-- ai-agent-prompt:start -->

    <details>
    <summary><picture><img src="bot.svg" alt=""></picture> Prompt to fix issue</summary>
    <dl>
    <dd>

    ```
    Review comment at @docs/run.md around lines 12 - 13
    ```

    </dd>
    </dl>
    </details>

    <!-- ai-agent-prompt:end --></li>
    <li><div><strong>Scope the route preconditions to API cases.</strong></div>
    <div><code>docs/run.md</code>, lines <code>29–30</code></div>
    <details>
    <summary>Suggested fix</summary><pre><code class="language-diff">-2. Map ports to apps
    +2. For API cases, map ports to apps
    </code></pre>
    </details><div>Apply the same API-case scope to item 5.</div></li>
    </ol>
    </dd></dl>
    </details>

    > [!NOTE]
    > Quiet mode is enabled, so only the most important comments were posted inline.

    <details>
    <summary><picture><img src="bot.svg" alt=""></picture> Prompt to fix all issues</summary>
    <dl>
    <dd>

    ```
    Other comments: duplicated agent prompt
    ```

    </dd>
    </dl>
    </details>

    <h6>
    <details>
    <summary><picture><img src="info.svg" alt=""></picture> Review info</summary>
    <dl>
    <dd>

    <details>
    <summary><picture><img src="file.svg" alt=""></picture> Files selected for processing: 9</summary>
    <dl>
    <dd>

    * `.coderabbit.yaml`

    </dd>
    </dl>
    </details>

    </dd>
    </dl>
    </details>
    </h6>
    """)

# Shape of a CodeRabbit review body listing additional findings one block each: the summary is a
# severity badge followed by the finding title.
ADDITIONAL_FINDINGS_REVIEW = textwrap.dedent("""\
    ### Additional findings (2)

    <details open>
    <summary><sub><picture><source srcset="major-dark.svg" /><img alt="Major" src="major.svg" />\
    </picture></sub> <strong>Name ADR 0003 in the rationale.</strong></summary>

    <div><code>src/ext.ts</code>, lines <code>65–69</code> · <strong>Low value</strong></div>
    <ul>
    <li>Add ADR 0003 to this comment.</li>
    </ul>

    <details>
    <summary><picture><img src="bot.svg" alt=""></picture> Prompt to fix issue</summary>
    <dl><dd>

    ```
    Review comment at @src/ext.ts around lines 65 - 69
    ```

    </dd></dl>
    </details>

    </details>

    <details>
    <summary><sub><picture><img width="72" alt="Minor" src="minor.svg" /></picture></sub> \
    <strong>Remove the success-log assertion.</strong></summary>

    <div><code>src/consumer.spec.ts</code>, lines <code>180</code></div>
    <ul>
    <li>The payload assertions already verify reattachment.</li>
    </ul>
    </details>
    """)

# Shape of a CodeRabbit review body whose quiet-mode findings sit in one group: the summary is a
# padded group badge, a separator, and the count.
BADGE_COUNTED_GROUP_REVIEW = textwrap.dedent("""\
    #### Inline Comments

    <dl><dd>

    <details>
    <summary>&nbsp;&nbsp;<sub><picture><source srcset="additional-comments-dark.svg" />\
    <img width="136" alt="Additional comments" src="additional-comments.svg" /></picture></sub> \
    · 3</summary>

    <dl><dd>
    <ol>
    <li><div><strong>Log the stored assignment-title change.</strong></div>
    <div><code>src/link.service.ts</code>, lines <code>127</code> · <strong>Minor</strong></div>
    <ul>
    <li>This write has no matching state-change log.</li>
    </ul>

    <details>
    <summary><picture><img src="bot.svg" alt=""></picture> Prompt to fix issue</summary>
    <dl><dd>

    ```
    Review comment at @src/link.service.ts at line 127
    ```

    </dd></dl>
    </details>
    </li>
    </ol>
    </dd></dl>
    </details>

    </dd></dl>
    """)

# Shape of the CodeRabbit walkthrough comment: the merge-risk assessment is collapsed next to
# boilerplate blocks.
WALKTHROUGH = textwrap.dedent("""\
    ### Walkthrough

    The changes update CodeRabbit configuration and repository guidance.

    <details>
    <summary><strong>Merge Risk:</strong> <strong><picture><img src="risk.svg" alt=""></picture> \
    Moderate</strong> · previous review <code>80aba</code></summary>
    <dl>
    <dd>
    <br>

    <!-- final_review_risk_start -->
    The new backfill guidance could lead reviewers to dismiss real deploy-time failures.
    <!-- final_review_risk_end -->

    </dd>
    </dl>
    </details>

    <details>
    <summary><strong>Pre-merge checks: <sup><picture><img alt="Passed"></picture></sup> 4</strong>\
    </summary>
    <dl>
    <dd>

    <details>
    <summary><strong>Full details: Title check</strong></summary>
    The title is a single, concise conventional-commit style sentence.
    </details>

    </dd>
    </dl>
    </details>
    """)


class SanitizeBotBodyTest(unittest.TestCase):
    def test_keeps_coderabbit_outside_diff_findings(self) -> None:
        text = sanitize_bot_body(OUTSIDE_DIFF_REVIEW, "coderabbitai")

        self.assertIn("guard.sh:4-9", text)
        self.assertIn("Match flagged and admin commands in Cursor.", text)
        self.assertNotIn("Prompt for AI Agents", text)
        self.assertNotIn("duplicated agent prompt", text)

    def test_keeps_coderabbit_findings_grouped_in_collapsed_comment_blocks(self) -> None:
        for login in ("coderabbitai", "coderabbitai[bot]"):
            text = sanitize_bot_body(QUIET_REVIEW, login)

            self.assertIn("Other comments: 1", text)
            self.assertIn("db/V1.420__views.sql: 1", text)
            self.assertIn("`21-24`", text)
            self.assertIn("Preserve legacy partner domains in the reporting view.", text)

    def test_keeps_coderabbit_findings_grouped_by_severity_badge(self) -> None:
        text = sanitize_bot_body(SEVERITY_GROUPED_REVIEW, "coderabbitai[bot]")

        self.assertIn("Major: 1", text)
        self.assertIn("Do not dismiss backfill gaps.", text)
        self.assertIn("Minor: 2", text)
        self.assertIn("Make the run prefix unique per execution.", text)
        self.assertIn("docs/run.md, lines 12–13", text)
        self.assertIn("Two scripts started in the same second get the same RUN value.", text)
        self.assertIn("Scope the route preconditions to API cases.", text)
        self.assertIn("Apply the same API-case scope to item 5.", text)

    def test_keeps_coderabbit_additional_findings_listed_one_per_block(self) -> None:
        text = sanitize_bot_body(ADDITIONAL_FINDINGS_REVIEW, "coderabbitai[bot]")

        self.assertIn("Major: Name ADR 0003 in the rationale.", text)
        self.assertIn("src/ext.ts, lines 65–69", text)
        self.assertIn("Add ADR 0003 to this comment.", text)
        self.assertIn("Minor: Remove the success-log assertion.", text)
        self.assertIn("The payload assertions already verify reattachment.", text)
        self.assertNotIn("Prompt to fix issue", text)
        self.assertNotIn("Review comment at", text)

    def test_keeps_coderabbit_findings_in_a_badge_counted_group(self) -> None:
        text = sanitize_bot_body(BADGE_COUNTED_GROUP_REVIEW, "coderabbitai[bot]")

        self.assertIn("Additional comments: 3", text)
        self.assertIn("Log the stored assignment-title change.", text)
        self.assertIn("src/link.service.ts, lines 127", text)
        self.assertIn("This write has no matching state-change log.", text)
        self.assertNotIn("Prompt to fix issue", text)

    def test_drops_coderabbit_boilerplate_around_severity_groups(self) -> None:
        text = sanitize_bot_body(SEVERITY_GROUPED_REVIEW, "coderabbitai[bot]")

        for noise in (
            "Prompt to fix",
            "Review comment at",
            "Suggested fix",
            "For API cases, map ports",
            "duplicated agent prompt",
            "Review info",
            "Files selected for processing",
        ):
            self.assertNotIn(noise, text)

    def test_keeps_coderabbit_merge_risk_assessment(self) -> None:
        text = sanitize_bot_body(WALKTHROUGH, "coderabbitai[bot]")

        self.assertIn("Merge Risk:", text)
        self.assertIn("Moderate", text)
        self.assertIn("could lead reviewers to dismiss real deploy-time failures", text)
        self.assertNotIn("Pre-merge checks", text)
        self.assertNotIn("Title check", text)

    def test_drops_every_collapsed_block_for_bots_without_a_policy(self) -> None:
        text = sanitize_bot_body(QUIET_REVIEW, "other-bot[bot]")

        self.assertIn("Quiet mode is enabled", text)
        self.assertNotIn("Other comments", text)
        self.assertNotIn("Preserve legacy partner domains", text)

    def test_drops_coderabbit_boilerplate_collapsed_blocks(self) -> None:
        text = sanitize_bot_body(QUIET_REVIEW, "coderabbitai")

        for noise in (
            "Suggested fix",
            "Prompt for AI Agents",
            "Prompt to fix review comments",
            "duplicated agent prompt",
            "Review info",
            "Files selected for processing",
            "db.config.ts",
        ):
            self.assertNotIn(noise, text)


if __name__ == "__main__":
    unittest.main()
