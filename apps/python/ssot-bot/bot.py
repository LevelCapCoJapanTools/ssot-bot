"""ssot-bot: ssot-sync-controller から渡された指示をそのまま実行する GitHub App executor。

判断しない・加工しない・完全受動で動作する。
"""

import logging
import time
from typing import Any

import jwt
import requests

logger = logging.getLogger(__name__)

_GITHUB_API_BASE = "https://api.github.com"
_API_VERSION = "2022-11-28"
_REQUEST_TIMEOUT = 30
_BLOB_TIMEOUT = 60
_TREE_TIMEOUT = 60


def _generate_jwt(app_id: str, private_key: str) -> str:
    """GitHub App JWT を生成する。"""
    now = int(time.time())
    payload: dict[str, Any] = {
        "iat": now - 60,
        "exp": now + (10 * 60),
        "iss": app_id,
    }
    token: str = jwt.encode(payload, private_key, algorithm="RS256")
    return token


def _app_headers(app_jwt: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {app_jwt}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": _API_VERSION,
    }


def _installation_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": _API_VERSION,
    }


def _get_installation_token(
    app_id: str, private_key: str, owner: str, repo: str
) -> str:
    """Installation Token を取得する。"""
    app_jwt = _generate_jwt(app_id, private_key)
    headers = _app_headers(app_jwt)

    resp = requests.get(
        f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/installation",
        headers=headers,
        timeout=_REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    installation_id = resp.json()["id"]

    resp = requests.post(
        f"{_GITHUB_API_BASE}/app/installations/{installation_id}/access_tokens",
        headers=headers,
        timeout=_REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    token: str = resp.json()["token"]
    return token


def _get_branch_sha(token: str, owner: str, repo: str, branch: str) -> str:
    """ブランチの HEAD commit SHA を取得する。"""
    resp = requests.get(
        f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/git/refs/heads/{branch}",
        headers=_installation_headers(token),
        timeout=_REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    sha: str = resp.json()["object"]["sha"]
    return sha


def _get_commit_tree_sha(token: str, owner: str, repo: str, commit_sha: str) -> str:
    """commit の tree SHA を取得する。"""
    resp = requests.get(
        f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/git/commits/{commit_sha}",
        headers=_installation_headers(token),
        timeout=_REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    tree_sha: str = resp.json()["tree"]["sha"]
    return tree_sha


def _create_blob(token: str, owner: str, repo: str, content_b64: str) -> str:
    """blob を作成し SHA を返す。content_b64 は BASE64 エンコード済み文字列。"""
    resp = requests.post(
        f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/git/blobs",
        headers=_installation_headers(token),
        json={"content": content_b64, "encoding": "base64"},
        timeout=_BLOB_TIMEOUT,
    )
    resp.raise_for_status()
    sha: str = resp.json()["sha"]
    return sha


def _create_tree(
    token: str,
    owner: str,
    repo: str,
    base_tree_sha: str,
    tree_entries: list[dict[str, Any]],
) -> str:
    """tree を作成し SHA を返す。"""
    resp = requests.post(
        f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/git/trees",
        headers=_installation_headers(token),
        json={"base_tree": base_tree_sha, "tree": tree_entries},
        timeout=_TREE_TIMEOUT,
    )
    resp.raise_for_status()
    sha: str = resp.json()["sha"]
    return sha


def _create_commit(
    token: str,
    owner: str,
    repo: str,
    message: str,
    tree_sha: str,
    parent_sha: str,
) -> str:
    """commit を作成し SHA を返す。"""
    resp = requests.post(
        f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/git/commits",
        headers=_installation_headers(token),
        json={"message": message, "tree": tree_sha, "parents": [parent_sha]},
        timeout=_REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    sha: str = resp.json()["sha"]
    return sha


def _create_branch(token: str, owner: str, repo: str, branch: str, sha: str) -> None:
    """ブランチを新規作成する。既存の場合は 422 が発生しそのまま伝播する。"""
    resp = requests.post(
        f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/git/refs",
        headers=_installation_headers(token),
        json={"ref": f"refs/heads/{branch}", "sha": sha},
        timeout=_REQUEST_TIMEOUT,
    )
    resp.raise_for_status()


def _add_labels(
    token: str, owner: str, repo: str, issue_number: int, labels: list[str]
) -> None:
    """Issue/PR にラベルを追加する。"""
    resp = requests.post(
        f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/issues/{issue_number}/labels",
        headers=_installation_headers(token),
        json={"labels": labels},
        timeout=_REQUEST_TIMEOUT,
    )
    resp.raise_for_status()


def _create_pull_request(
    token: str,
    owner: str,
    repo: str,
    title: str,
    body: str,
    head: str,
    base: str,
    labels: list[str],
) -> dict[str, Any]:
    """PR を新規作成する。"""
    resp = requests.post(
        f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/pulls",
        headers=_installation_headers(token),
        json={"title": title, "body": body, "head": head, "base": base},
        timeout=_REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    pr: dict[str, Any] = resp.json()

    if labels:
        _add_labels(token, owner, repo, pr["number"], labels)

    return pr


def execute(payload: dict[str, Any], app_id: str, private_key: str) -> dict[str, Any]:
    """ssot-sync-controller からの JSON ペイロードを受け取り、指示を一切変えずに実行する。

    Args:
        payload: ssot-sync-controller から渡された指示 JSON。
        app_id: GitHub App の App ID。
        private_key: GitHub App の RSA 秘密鍵（PEM 文字列）。

    Returns:
        PR の URL と番号を含む辞書。
    """
    owner, repo = payload["repo"].split("/", 1)
    base_branch: str = payload["base_branch"]
    head_branch: str = payload["head_branch"]
    commit_spec: dict[str, Any] = payload["commit"]
    pr_spec: dict[str, Any] = payload["pull_request"]

    logger.info("Installation Token 取得中: repo=%s", payload["repo"])
    token = _get_installation_token(app_id, private_key, owner, repo)

    logger.info("ベースブランチ SHA 取得中: branch=%s", base_branch)
    base_sha = _get_branch_sha(token, owner, repo, base_branch)
    base_tree_sha = _get_commit_tree_sha(token, owner, repo, base_sha)

    logger.info("Tree エントリ構築中: files=%d", len(commit_spec["files"]))
    tree_entries: list[dict[str, Any]] = []
    for file_spec in commit_spec["files"]:
        path: str = file_spec["path"]
        if file_spec.get("delete"):
            tree_entries.append(
                {"path": path, "mode": "100644", "type": "blob", "sha": None}
            )
        else:
            blob_sha = _create_blob(token, owner, repo, file_spec["content"])
            mode: str = file_spec.get("mode", "100644")
            tree_entries.append(
                {"path": path, "mode": mode, "type": "blob", "sha": blob_sha}
            )

    logger.info("Tree 作成中")
    new_tree_sha = _create_tree(token, owner, repo, base_tree_sha, tree_entries)

    logger.info("Commit 作成中")
    new_commit_sha = _create_commit(
        token, owner, repo, commit_spec["message"], new_tree_sha, base_sha
    )

    logger.info("ブランチ作成中: branch=%s", head_branch)
    _create_branch(token, owner, repo, head_branch, new_commit_sha)

    logger.info("PR 作成中: title=%s", pr_spec["title"])
    pr = _create_pull_request(
        token,
        owner,
        repo,
        pr_spec["title"],
        pr_spec.get("body", ""),
        head_branch,
        base_branch,
        pr_spec.get("labels", []),
    )

    logger.info("完了: pr_url=%s", pr["html_url"])
    return {"pr_url": pr["html_url"], "pr_number": pr["number"]}
