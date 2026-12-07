-- Governance gate: personal info repo (private-sensitive-repo) must never enter raw or mart tables.
SELECT repo_name
FROM {{ source('raw', 'github_repos') }}
WHERE LOWER(repo_name) = 'private-sensitive-repo'
UNION ALL
SELECT repo_name
FROM {{ ref('mart_github_repos') }}
WHERE LOWER(repo_name) = 'private-sensitive-repo'
UNION ALL
SELECT repo_name
FROM {{ source('raw', 'github_dependabot_alerts') }}
WHERE LOWER(repo_name) = 'private-sensitive-repo'
UNION ALL
SELECT repo_name
FROM {{ ref('mart_github_dependabot_delta') }}
WHERE LOWER(repo_name) = 'private-sensitive-repo'
