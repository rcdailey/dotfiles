"""Dataclasses mapping Linear GraphQL response fields."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Self


def priority_label(p: int) -> str:
    """Map Linear priority integer to human-readable label."""
    return {0: "None", 1: "Urgent", 2: "High", 3: "Medium", 4: "Low"}.get(p, str(p))


@dataclass
class Label:
    """Linear issue label."""

    id: str | None
    name: str | None
    color: str | None
    is_group: bool = False
    parent_name: str | None = None

    @classmethod
    def from_graphql(cls, data: dict) -> Self:
        parent = data.get("parent") or {}
        return cls(
            id=data.get("id"),
            name=data.get("name"),
            color=data.get("color"),
            is_group=bool(data.get("isGroup")),
            parent_name=parent.get("name"),
        )


@dataclass
class Cycle:
    """Linear cycle: one of a team's numbered, fixed-length work periods.

    ``starts_at`` and ``ends_at`` are UTC timestamps; ``ends_at`` is the moment the cycle ends,
    an exclusive bound. ``timezone`` is the owning team's IANA time zone, which Linear schedules
    cycles in.
    """

    number: int
    name: str | None
    starts_at: str
    ends_at: str
    timezone: str | None

    @classmethod
    def from_graphql(cls, data: dict) -> Self:
        return cls(
            number=int(data["number"]),
            name=data.get("name"),
            starts_at=data["startsAt"],
            ends_at=data["endsAt"],
            timezone=(data.get("team") or {}).get("timezone"),
        )


@dataclass
class Issue:
    """Linear issue."""

    id: str | None
    identifier: str | None
    title: str | None
    description: str | None
    state_name: str | None
    state_type: str | None
    priority: int
    assignee_name: str | None
    labels: list[str] = field(default_factory=list)
    created_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    updated_at: str | None = None
    url: str | None = None
    estimate: float | None = None
    parent_identifier: str | None = None
    parent_title: str | None = None
    children: list[dict] = field(default_factory=list)
    comment_count: int = 0
    project_name: str | None = None
    project_state: str | None = None
    milestone_name: str | None = None
    cycle: Cycle | None = None
    documents: list[dict] = field(default_factory=list)
    # Work-order positions, lower first: sort_order is workspace-wide (every manually ordered
    # list); sub_issue_sort_order applies only among the parent's sub-issues.
    sort_order: float | None = None
    sub_issue_sort_order: float | None = None

    @classmethod
    def from_graphql(cls, data: dict) -> Self:
        state = data.get("state") or {}
        assignee = data.get("assignee") or {}
        label_nodes = (data.get("labels") or {}).get("nodes", [])
        raw_estimate = data.get("estimate")
        parent = data.get("parent") or {}
        child_nodes = (data.get("children") or {}).get("nodes", [])
        comment_nodes = (data.get("comments") or {}).get("nodes", [])
        project = data.get("project") or {}
        comment_count = len(comment_nodes)
        cycle = data.get("cycle")
        return cls(
            id=data.get("id"),
            identifier=data.get("identifier"),
            title=data.get("title"),
            description=data.get("description"),
            state_name=state.get("name"),
            state_type=state.get("type"),
            priority=int(data.get("priority", 0)),
            assignee_name=assignee.get("name"),
            labels=[ln.get("name", "") for ln in label_nodes if ln.get("name")],
            created_at=data.get("createdAt"),
            started_at=data.get("startedAt"),
            completed_at=data.get("completedAt"),
            updated_at=data.get("updatedAt"),
            url=data.get("url"),
            estimate=float(raw_estimate) if raw_estimate is not None else None,
            parent_identifier=parent.get("identifier"),
            parent_title=parent.get("title"),
            children=child_nodes,
            comment_count=comment_count,
            project_name=project.get("name"),
            project_state=project.get("state"),
            milestone_name=(data.get("projectMilestone") or {}).get("name"),
            cycle=Cycle.from_graphql(cycle) if cycle else None,
            documents=(data.get("documents") or {}).get("nodes", []),
            sort_order=data.get("sortOrder"),
            sub_issue_sort_order=data.get("subIssueSortOrder"),
        )


@dataclass
class Comment:
    """Linear issue comment."""

    id: str | None
    body: str | None
    author: str
    created_at: str | None
    updated_at: str | None
    parent_id: str | None = None
    synced_services: list[str] = field(default_factory=list)

    @classmethod
    def from_graphql(cls, data: dict) -> Self:
        # Comments that sync in from integrations such as Slack have no Linear user.
        author = next(
            (
                source["name"]
                for key in ("user", "externalUser", "botActor")
                if (source := data.get(key)) and source.get("name")
            ),
            "unknown",
        )
        # One thread can sync to several entities on the same service; name each service once.
        services = list(
            dict.fromkeys(s["service"] for s in data.get("syncedWith") or [] if s.get("service"))
        )
        return cls(
            id=data.get("id"),
            body=data.get("body"),
            author=author,
            created_at=data.get("createdAt"),
            updated_at=data.get("updatedAt"),
            parent_id=(data.get("parent") or {}).get("id"),
            synced_services=services,
        )


@dataclass
class Project:
    """Linear project."""

    id: str | None
    name: str | None
    state: str | None
    start_date: str | None
    target_date: str | None
    url: str | None = None
    description: str | None = None
    content: str | None = None
    external_links: list[dict] = field(default_factory=list)
    members: list[str] = field(default_factory=list)
    teams: list[dict] = field(default_factory=list)
    issues_page: dict = field(default_factory=dict)
    milestones: list[dict] = field(default_factory=list)
    project_updates: list[dict] = field(default_factory=list)

    @classmethod
    def from_graphql(cls, data: dict) -> Self:
        member_nodes = (data.get("members") or {}).get("nodes", [])
        team_nodes = (data.get("teams") or {}).get("nodes", [])
        milestone_nodes = (data.get("projectMilestones") or {}).get("nodes", [])
        update_nodes = (data.get("projectUpdates") or {}).get("nodes", [])
        return cls(
            id=data.get("id"),
            name=data.get("name"),
            state=data.get("state"),
            start_date=data.get("startDate"),
            target_date=data.get("targetDate"),
            url=data.get("url"),
            description=data.get("description"),
            content=data.get("content"),
            external_links=(data.get("externalLinks") or {}).get("nodes", []),
            members=[m.get("name", "") for m in member_nodes if m.get("name")],
            teams=team_nodes,
            issues_page=data.get("issues") or {},
            milestones=milestone_nodes,
            project_updates=update_nodes,
        )


@dataclass
class Milestone:
    """Linear project milestone."""

    id: str | None
    name: str | None
    description: str | None
    target_date: str | None
    status: str | None
    progress: float | None
    project_name: str | None

    @classmethod
    def from_graphql(cls, data: dict) -> Self:
        project = data.get("project") or {}
        raw_progress = data.get("progress")
        return cls(
            id=data.get("id"),
            name=data.get("name"),
            description=data.get("description"),
            target_date=data.get("targetDate"),
            status=data.get("status"),
            progress=float(raw_progress) if raw_progress is not None else None,
            project_name=project.get("name"),
        )


@dataclass
class Document:
    """Linear document."""

    id: str
    title: str
    content: str | None
    updated_at: str | None
    project_name: str | None
    creator_name: str | None = None
    url: str | None = None
    issue_identifier: str | None = None
    issue_title: str | None = None
    trashed: bool = False

    @classmethod
    def from_graphql(cls, data: dict) -> Self:
        project = data.get("project") or {}
        creator = data.get("creator") or {}
        issue = data.get("issue") or {}
        return cls(
            id=data["id"],
            title=data["title"],
            content=data.get("content"),
            updated_at=data.get("updatedAt"),
            project_name=project.get("name"),
            creator_name=creator.get("name"),
            url=data.get("url"),
            issue_identifier=issue.get("identifier"),
            issue_title=issue.get("title"),
            trashed=bool(data.get("trashed")),
        )


@dataclass
class ProjectUpdate:
    """Linear project update."""

    id: str | None
    body: str | None
    health: str | None
    created_at: str | None
    user_name: str | None
    project_name: str | None = None

    @classmethod
    def from_graphql(cls, data: dict) -> Self:
        user = data.get("user") or {}
        project = data.get("project") or {}
        return cls(
            id=data.get("id"),
            body=data.get("body"),
            health=data.get("health"),
            created_at=data.get("createdAt"),
            user_name=user.get("name"),
            project_name=project.get("name"),
        )
