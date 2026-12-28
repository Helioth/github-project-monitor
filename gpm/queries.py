"""The GraphQL questions, and what is kept of the answers. No network here."""

from .github import dig

MAINTAINERS = "OWNER", "MEMBER", "COLLABORATOR"  # who answers on behalf of the project
CAN_PUSH = "ADMIN", "MAINTAIN", "WRITE"  # to whom GitHub gives the traffic
FAILED = "FAILURE", "ERROR"
EXCERPT = 300  # characters kept of a comment

_LISTED = """
fragment listed on Repository{
  databaseId id nameWithOwner description createdAt isPrivate isFork isArchived viewerPermission
}"""
_PAGE = "pageInfo{hasNextPage endCursor}"

VIEWER = "{ viewer{ login organizations(first: 100){ nodes{ login } } } }"
LOGIN = "{ viewer{ login } }"  # for a token that may not list the organisations

# The repositories that belong to a user or to an organisation
OWNED = f"""{_LISTED}
query($login: String!, $cursor: String){{
  repositoryOwner(login: $login){{
    repositories(first: 100, after: $cursor, ownerAffiliations: [OWNER]){{ {_PAGE} nodes{{ ...listed }} }}
  }}
}}"""

BY_NAME = f"""{_LISTED}
query($owner: String!, $name: String!){{ repository(owner: $owner, name: $name){{ ...listed }} }}"""

DETAILS = f"""{_LISTED}
query($ids: [ID!]!){{
  nodes(ids: $ids){{ ... on Repository{{
    ...listed
    stargazerCount forkCount
    watchers{{ totalCount }}
    issues(states: OPEN){{ totalCount }}
    pullRequests(states: OPEN){{ totalCount }}
    everyIssue: issues{{ totalCount }}
    everyPull: pullRequests{{ totalCount }}
    releases{{ totalCount }}
    lastIssue: issues(first: 1, orderBy: {{field: UPDATED_AT, direction: DESC}}){{ nodes{{ updatedAt }} }}
    lastPull: pullRequests(first: 1, orderBy: {{field: UPDATED_AT, direction: DESC}}){{ nodes{{ updatedAt }} }}
    defaultBranchRef{{ name target{{ ... on Commit{{ oid committedDate statusCheckRollup{{ state }} }} }} }}
  }} }}
}}"""

# What GitHub may refuse in this answer, as it is said in the window
PARTS = {
    "stargazerCount": "stars", "forkCount": "forks", "watchers": "watchers", "releases": "releases",
    "issues": "issues", "everyIssue": "issues", "lastIssue": "issues",
    "pullRequests": "pull requests", "everyPull": "pull requests", "lastPull": "pull requests",
    "defaultBranchRef": "tests of the branch",
}  # fmt: skip

# The dates of everything that ever happened, to rebuild the totals of the past
_DATED = (
    "query($id: ID!, $order: {}!, $cursor: String){{ node(id: $id){{ ... on Repository{{"
    " {}(first: 100, after: $cursor, orderBy: $order){{ {} nodes{{ {} }} }} }} }} }}"
)
PAST = {
    "forks": _DATED.format("RepositoryOrder", "forks", _PAGE, "createdAt"),
    "issues": _DATED.format("IssueOrder", "issues", _PAGE, "createdAt closedAt updatedAt"),
    "pulls": _DATED.format("IssueOrder", "pullRequests", _PAGE, "createdAt closedAt updatedAt"),
}
OLDEST_FIRST = {"field": "CREATED_AT", "direction": "ASC"}  # what changes meanwhile does not move
LATEST_FIRST = {
    "forks": {"field": "CREATED_AT", "direction": "DESC"},
    "issues": {"field": "UPDATED_AT", "direction": "DESC"},
    "pulls": {"field": "UPDATED_AT", "direction": "DESC"},
}

_WORDS = """
fragment who on Comment{ author{ __typename login } authorAssociation createdAt }
fragment talk on Comment{ ...who bodyText }"""
_ITEM = "id number title url state updatedAt ...who"
_BACKWARDS = "pageInfo{ hasPreviousPage startCursor }"
_COMMENTS = f"{_BACKWARDS} nodes{{ url ...talk }}"
_REVIEWS = f"{_BACKWARDS} nodes{{ id url ...talk comments(last: 30){{ {_COMMENTS} }} }}"

# What was said in the issues or in the pull requests, the last updated first
ISSUES = f"""{_WORDS}
query($id: ID!, $since: DateTime!, $cursor: String){{
  node(id: $id){{ ... on Repository{{
    issues(first: 50, after: $cursor, filterBy: {{since: $since}}, orderBy: {{field: UPDATED_AT, direction: DESC}}){{
      {_PAGE} nodes{{ {_ITEM} closedAt comments(last: 100){{ {_COMMENTS} }} }}
    }}
  }} }}
}}"""
PULLS = f"""{_WORDS}
query($id: ID!, $cursor: String){{
  node(id: $id){{ ... on Repository{{
    pullRequests(first: 20, after: $cursor, orderBy: {{field: UPDATED_AT, direction: DESC}}){{
      {_PAGE} nodes{{ {_ITEM} closedAt comments(last: 100){{ {_COMMENTS} }}
        reviews(last: 30){{ {_REVIEWS} }} }}
    }}
  }} }}
}}"""
# When there is more of them than in the answers above
EARLIER = {
    "comments": f"""{_WORDS}
query($id: ID!, $before: String){{
  node(id: $id){{
    ... on Issue{{ comments(last: 100, before: $before){{ {_COMMENTS} }} }}
    ... on PullRequest{{ comments(last: 100, before: $before){{ {_COMMENTS} }} }}
    ... on PullRequestReview{{ comments(last: 100, before: $before){{ {_COMMENTS} }} }}
  }}
}}""",
    "reviews": f"""{_WORDS}
query($id: ID!, $before: String){{
  node(id: $id){{ ... on PullRequest{{ reviews(last: 30, before: $before){{ {_REVIEWS} }} }} }}
}}""",
}


def presence(numbers):
    """The question that tells which issues and pull requests of a repository still exist."""
    asked = " ".join(
        f"n{number}: issueOrPullRequest(number: {number}){{ ... on Issue{{ url }} ... on PullRequest{{ url }} }}"
        for number in numbers
    )
    return f"query($id: ID!){{ node(id: $id){{ ... on Repository{{ {asked} }} }} }}"


# What is asked of you by name, in all of GitHub
_ASKED = "title url repository{ databaseId nameWithOwner } ...who comments(last: 20){ nodes{ ...who } }"
SEARCH = f"""
fragment who on Comment{{ author{{ __typename login }} authorAssociation createdAt }}
query($query: String!, $cursor: String){{
  search(type: ISSUE, first: 50, after: $cursor, query: $query){{
    {_PAGE} nodes{{ ... on Issue{{ {_ASKED} }} ... on PullRequest{{ {_ASKED} }} }}
  }}
}}"""
SEARCHES = {
    "review": "is:open is:pr archived:false review-requested:@me sort:updated-desc",
    "assigned": "is:open archived:false assignee:@me sort:updated-desc",
}
ASKED = {"review": "requests for your review", "assigned": "what is assigned to you"}  # as they are said


def repository_facts(node):
    """The columns of the table of the repositories."""
    branch = node.get("defaultBranchRef")
    return {
        "github_id": node["databaseId"],
        "node_id": node["id"],
        "name": node["nameWithOwner"],
        "description": node.get("description") or "",
        "created": node["createdAt"][:10],
        "private": int(node["isPrivate"]),
        "fork": int(node["isFork"]),
        "archived": int(node["isArchived"]),
        "permission": node.get("viewerPermission"),
        "branch": dig(branch, "name"),
        "head": dig(branch, "target", "oid"),
    }


def repository_counts(node):
    """The totals of today. One that GitHub did not give is None, never 0."""
    return {
        "stars": node.get("stargazerCount"),
        "forks": node.get("forkCount"),
        "watchers": dig(node, "watchers", "totalCount"),
        "issues": dig(node, "issues", "totalCount"),
        "pulls": dig(node, "pullRequests", "totalCount"),
    }


def failed_tests(node, repository):
    """The failure of the last commit of the default branch, if there is one."""
    commit = dig(node, "defaultBranchRef", "target")
    if dig(commit, "statusCheckRollup", "state") not in FAILED:
        return []
    name = node["nameWithOwner"]
    return [
        {
            "url": f"https://github.com/{name}/commit/{commit['oid']}/checks",
            "repository": repository,
            "name": name,
            "title": node["defaultBranchRef"]["name"],
            "actor": None,
            "at": commit["committedDate"],
        }
    ]


# ---------------------------------------------------------------------------- who said what


def _login(word):
    return (word.get("author") or {}).get("login") or "a deleted account"


def _is_mine(word, me):
    return _login(word).lower() == me.lower()


def _is_a_bot(word):
    return (word.get("author") or {}).get("__typename") == "Bot"


def _nodes(data, *path):
    return [node for node in dig(data, *path, "nodes") or [] if node]


def words(item, kind):
    """Everything said in an issue or in a pull request, as (kind, word), its opening first."""
    said = [("comment", comment) for comment in _nodes(item, "comments")]
    for review in _nodes(item, "reviews"):
        remarks = [("comment", remark) for remark in _nodes(review, "comments")]
        # An answer to a remark is stored by GitHub as a review without a text
        said += remarks if remarks and not review.get("bodyText") else [("review", review), *remarks]
    return [(kind, item), *sorted(said, key=lambda pair: pair[1]["createdAt"])]


def events(item, kind, me):
    """What the others did."""
    return [
        {
            "url": word["url"],
            "kind": what,
            "title": item["title"],
            "actor": _login(word),
            "at": word["createdAt"],
            "text": (word.get("bodyText") or "")[:EXCERPT],
        }
        for what, word in words(item, kind)
        if not _is_mine(word, me)
    ]


def waiting(item, kind, me, repository, name):
    """The last word of an issue or of a pull request, if it comes from outside and is still unanswered."""
    said = [(what, word) for what, word in words(item, kind) if not _is_a_bot(word)]
    if not said:
        return None
    what, last = said[-1]
    from_outside = not _is_mine(last, me) and last.get("authorAssociation") not in MAINTAINERS
    closed = item.get("closedAt")
    if not from_outside or (closed and last["createdAt"] <= closed):
        return None
    verb = {"comment": "commented on", "review": "reviewed"}.get(what, "opened")
    return {
        "url": item["url"],
        "repository": repository,
        "name": name,
        "title": f"{verb} “{item['title']}”",
        "actor": _login(last),
        "at": last["createdAt"],
    }


def asked(item, me, repository):
    """An issue or a pull request that asks for you. It is new again when someone else speaks."""
    others = [word["createdAt"] for word in _nodes(item, "comments") if not _is_mine(word, me)]
    return {
        "url": item["url"],
        "repository": repository,
        "name": item["repository"]["nameWithOwner"],
        "title": item["title"],
        "actor": _login(item),
        "at": max([item["createdAt"], *others]),
    }
