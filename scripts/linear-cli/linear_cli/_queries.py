"""GraphQL documents and field selections that several command modules share.

A query or mutation used by one command module lives in that module. Documents interpolate
shared selections with f-strings.
"""

from __future__ import annotations

from linear_cli._graphql import PAGE_INFO

VIEWER_QUERY = "query { viewer { id name displayName email active } }"

# Fields echo_issue_summary renders, plus the work-order position views sort by; keep list
# queries to exactly this set.
ISSUE_SUMMARY_FIELDS = """
      id
      identifier
      title
      sortOrder
      priority
      estimate
      url
      createdAt
      startedAt
      completedAt
      updatedAt
      state { name type }
      assignee { name }
      labels { nodes { name } }
      project { name }
      projectMilestone { name }
      documents { nodes { id } }
"""

ISSUE_CONNECTION = f"{PAGE_INFO} nodes {{ {ISSUE_SUMMARY_FIELDS} }}"

ISSUES_QUERY = f"""
query Issues($filter: IssueFilter, $sort: [IssueSortInput!], $first: Int, $after: String) {{
  issues(first: $first, after: $after, filter: $filter, sort: $sort) {{ {ISSUE_CONNECTION} }}
}}
"""

COMMENT_FIELDS = """
        id body createdAt updatedAt parent { id } user { name } externalUser { name }
        botActor { name } syncedWith { service }
"""

COMMENTS_QUERY = f"""
query Comments($issueId: String!, $first: Int, $after: String) {{
  issue(id: $issueId) {{
    comments(first: $first, after: $after) {{ {PAGE_INFO} nodes {{ {COMMENT_FIELDS} }} }}
  }}
}}
"""

PROJECT_UPDATE_FIELDS = "id body health createdAt user { name }"
