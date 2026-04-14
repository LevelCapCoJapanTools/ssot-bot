"""ssot-bot のユニットテスト。

外部 API 呼び出しはすべてモックで隔離し、決定性を保つ。
"""

import time
from typing import Any
from unittest.mock import MagicMock, patch

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bot import (
    _create_blob,
    _create_branch,
    _create_commit,
    _create_pull_request,
    _create_tree,
    _generate_jwt,
    _get_branch_sha,
    _get_commit_tree_sha,
    _get_installation_token,
    execute,
)

# ---------------------------------------------------------------------------
# テスト用 RSA 鍵の生成
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def rsa_private_key_pem() -> str:
    """テスト用 RSA 秘密鍵（PEM 文字列）を返す。"""
    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )
    return private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")


# ---------------------------------------------------------------------------
# _generate_jwt
# ---------------------------------------------------------------------------


class TestGenerateJwt:
    def test_returns_valid_jwt(self, rsa_private_key_pem: str) -> None:
        """生成された JWT が有効で iss/iat/exp を含むこと。"""
        app_id = "12345"
        token = _generate_jwt(app_id, rsa_private_key_pem)

        assert isinstance(token, str)
        decoded = jwt.decode(token, options={"verify_signature": False})
        assert decoded["iss"] == app_id
        assert "iat" in decoded
        assert "exp" in decoded

    def test_iat_is_60_seconds_in_the_past(self, rsa_private_key_pem: str) -> None:
        """iat が現在時刻より約 60 秒前であること（クロックスキュー対応）。"""
        before = int(time.time())
        token = _generate_jwt("99", rsa_private_key_pem)
        after = int(time.time())

        decoded = jwt.decode(token, options={"verify_signature": False})
        assert decoded["iat"] <= before - 59
        assert decoded["iat"] >= after - 120

    def test_exp_is_10_minutes_from_now(self, rsa_private_key_pem: str) -> None:
        """exp が現在時刻から約 10 分後であること。"""
        before = int(time.time())
        token = _generate_jwt("99", rsa_private_key_pem)

        decoded = jwt.decode(token, options={"verify_signature": False})
        assert decoded["exp"] >= before + 540
        assert decoded["exp"] <= before + 660


# ---------------------------------------------------------------------------
# _get_installation_token
# ---------------------------------------------------------------------------


class TestGetInstallationToken:
    def test_returns_token(self, rsa_private_key_pem: str) -> None:
        """installation_id を取得してアクセストークンを返すこと。"""
        with patch("bot.requests.get") as mock_get, patch(
            "bot.requests.post"
        ) as mock_post:
            mock_get.return_value = MagicMock(
                status_code=200,
                json=lambda: {"id": 42},
            )
            mock_post.return_value = MagicMock(
                status_code=201,
                json=lambda: {"token": "ghs_test_token"},
            )

            token = _get_installation_token(
                "12345", rsa_private_key_pem, "owner", "repo"
            )

        assert token == "ghs_test_token"
        mock_get.assert_called_once()
        mock_post.assert_called_once()
        assert "42" in mock_post.call_args[0][0]

    def test_propagates_http_error(self, rsa_private_key_pem: str) -> None:
        """GitHub API がエラーを返したとき例外が伝播すること。"""
        with patch("bot.requests.get") as mock_get:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.side_effect = Exception("404 Not Found")
            mock_get.return_value = mock_resp

            with pytest.raises(Exception, match="404 Not Found"):
                _get_installation_token("12345", rsa_private_key_pem, "owner", "repo")


# ---------------------------------------------------------------------------
# _get_branch_sha
# ---------------------------------------------------------------------------


class TestGetBranchSha:
    def test_returns_sha(self) -> None:
        with patch("bot.requests.get") as mock_get:
            mock_get.return_value = MagicMock(
                status_code=200,
                json=lambda: {"object": {"sha": "abc123"}},
            )
            sha = _get_branch_sha("token", "owner", "repo", "main")

        assert sha == "abc123"

    def test_propagates_error(self) -> None:
        with patch("bot.requests.get") as mock_get:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.side_effect = Exception("422 error")
            mock_get.return_value = mock_resp

            with pytest.raises(Exception, match="422 error"):
                _get_branch_sha("token", "owner", "repo", "main")


# ---------------------------------------------------------------------------
# _get_commit_tree_sha
# ---------------------------------------------------------------------------


class TestGetCommitTreeSha:
    def test_returns_tree_sha(self) -> None:
        with patch("bot.requests.get") as mock_get:
            mock_get.return_value = MagicMock(
                status_code=200,
                json=lambda: {"tree": {"sha": "tree_abc"}},
            )
            sha = _get_commit_tree_sha("token", "owner", "repo", "commit_sha")

        assert sha == "tree_abc"


# ---------------------------------------------------------------------------
# _create_blob
# ---------------------------------------------------------------------------


class TestCreateBlob:
    def test_returns_blob_sha(self) -> None:
        with patch("bot.requests.post") as mock_post:
            mock_post.return_value = MagicMock(
                status_code=201,
                json=lambda: {"sha": "blob_sha_xyz"},
            )
            sha = _create_blob("token", "owner", "repo", "SGVsbG8=")

        assert sha == "blob_sha_xyz"
        call_kwargs = mock_post.call_args[1]
        assert call_kwargs["json"]["encoding"] == "base64"
        assert call_kwargs["json"]["content"] == "SGVsbG8="


# ---------------------------------------------------------------------------
# _create_tree
# ---------------------------------------------------------------------------


class TestCreateTree:
    def test_returns_tree_sha(self) -> None:
        entries: list[dict[str, Any]] = [
            {"path": "a.txt", "mode": "100644", "type": "blob", "sha": "blob1"}
        ]
        with patch("bot.requests.post") as mock_post:
            mock_post.return_value = MagicMock(
                status_code=201,
                json=lambda: {"sha": "new_tree_sha"},
            )
            sha = _create_tree("token", "owner", "repo", "base_tree", entries)

        assert sha == "new_tree_sha"
        call_kwargs = mock_post.call_args[1]
        assert call_kwargs["json"]["base_tree"] == "base_tree"
        assert call_kwargs["json"]["tree"] == entries


# ---------------------------------------------------------------------------
# _create_commit
# ---------------------------------------------------------------------------


class TestCreateCommit:
    def test_returns_commit_sha(self) -> None:
        with patch("bot.requests.post") as mock_post:
            mock_post.return_value = MagicMock(
                status_code=201,
                json=lambda: {"sha": "commit_sha_new"},
            )
            sha = _create_commit(
                "token", "owner", "repo", "commit msg", "tree_sha", "parent_sha"
            )

        assert sha == "commit_sha_new"
        call_kwargs = mock_post.call_args[1]
        assert call_kwargs["json"]["message"] == "commit msg"
        assert call_kwargs["json"]["parents"] == ["parent_sha"]
        assert call_kwargs["json"]["tree"] == "tree_sha"


# ---------------------------------------------------------------------------
# _create_branch
# ---------------------------------------------------------------------------


class TestCreateBranch:
    def test_creates_branch(self) -> None:
        with patch("bot.requests.post") as mock_post:
            mock_post.return_value = MagicMock(status_code=201, json=lambda: {})
            _create_branch("token", "owner", "repo", "feature/x", "commit_sha")

        call_kwargs = mock_post.call_args[1]
        assert call_kwargs["json"]["ref"] == "refs/heads/feature/x"
        assert call_kwargs["json"]["sha"] == "commit_sha"

    def test_propagates_422_when_branch_exists(self) -> None:
        """ブランチが既存の場合 422 エラーをリトライせずそのまま伝播すること。"""
        with patch("bot.requests.post") as mock_post:
            mock_resp = MagicMock()
            mock_resp.raise_for_status.side_effect = Exception(
                "422 Reference already exists"
            )
            mock_post.return_value = mock_resp

            with pytest.raises(Exception, match="422 Reference already exists"):
                _create_branch("token", "owner", "repo", "feature/x", "sha")

        assert mock_post.call_count == 1  # リトライしない


# ---------------------------------------------------------------------------
# _create_pull_request
# ---------------------------------------------------------------------------


class TestCreatePullRequest:
    def test_creates_pr_without_labels(self) -> None:
        with patch("bot.requests.post") as mock_post:
            mock_post.return_value = MagicMock(
                status_code=201,
                json=lambda: {"html_url": "https://github.com/o/r/pull/1", "number": 1},
            )
            pr = _create_pull_request(
                "token", "owner", "repo", "title", "body", "head", "base", []
            )

        assert pr["number"] == 1
        assert mock_post.call_count == 1  # ラベル追加なし

    def test_creates_pr_with_labels(self) -> None:
        call_count = 0
        responses = [
            MagicMock(
                status_code=201,
                json=lambda: {"html_url": "https://github.com/o/r/pull/2", "number": 2},
            ),
            MagicMock(status_code=200, json=lambda: []),
        ]

        def side_effect(*args: Any, **kwargs: Any) -> MagicMock:
            nonlocal call_count
            resp = responses[call_count]
            call_count += 1
            return resp

        with patch("bot.requests.post", side_effect=side_effect) as mock_post:
            pr = _create_pull_request(
                "token", "owner", "repo", "title", "body", "head", "base", ["bug"]
            )

        assert pr["number"] == 2
        assert mock_post.call_count == 2  # PR 作成 + ラベル追加


# ---------------------------------------------------------------------------
# execute (統合)
# ---------------------------------------------------------------------------


class TestExecute:
    def _make_payload(self) -> dict[str, Any]:
        return {
            "repo": "myorg/myrepo",
            "base_branch": "main",
            "head_branch": "ssot/sync-20260414-120000",
            "commit": {
                "message": "ssot sync: 2026-04-14",
                "files": [
                    {
                        "path": "docs/file.md",
                        "content": "SGVsbG8gV29ybGQ=",
                        "mode": "100644",
                    },
                    {
                        "path": "docs/old.md",
                        "delete": True,
                    },
                ],
            },
            "pull_request": {
                "title": "SSOT sync 2026-04-14",
                "body": "自動同期 PR",
                "labels": [],
            },
        }

    def test_full_flow_success(self, rsa_private_key_pem: str) -> None:
        """正常系: 全 API 呼び出しが正しい順序と引数で実行されること。"""
        payload = self._make_payload()

        get_responses = [
            # installation ID
            MagicMock(status_code=200, json=lambda: {"id": 7}),
            # base branch SHA
            MagicMock(
                status_code=200, json=lambda: {"object": {"sha": "base_commit_sha"}}
            ),
            # commit tree SHA
            MagicMock(status_code=200, json=lambda: {"tree": {"sha": "base_tree_sha"}}),
        ]
        get_iter = iter(get_responses)

        post_responses = [
            # installation token
            MagicMock(status_code=201, json=lambda: {"token": "ghs_token"}),
            # create blob (docs/file.md)
            MagicMock(status_code=201, json=lambda: {"sha": "blob_sha_file"}),
            # create tree
            MagicMock(status_code=201, json=lambda: {"sha": "new_tree_sha"}),
            # create commit
            MagicMock(status_code=201, json=lambda: {"sha": "new_commit_sha"}),
            # create branch
            MagicMock(status_code=201, json=lambda: {}),
            # create PR
            MagicMock(
                status_code=201,
                json=lambda: {
                    "html_url": "https://github.com/myorg/myrepo/pull/10",
                    "number": 10,
                },
            ),
        ]
        post_iter = iter(post_responses)

        with patch("bot.requests.get", side_effect=lambda *a, **kw: next(get_iter)):
            with patch(
                "bot.requests.post", side_effect=lambda *a, **kw: next(post_iter)
            ):
                result = execute(payload, "12345", rsa_private_key_pem)

        assert result["pr_url"] == "https://github.com/myorg/myrepo/pull/10"
        assert result["pr_number"] == 10

    def test_tree_entries_include_delete_as_null_sha(
        self, rsa_private_key_pem: str
    ) -> None:
        """delete=true のファイルは sha=None で tree エントリに含まれること。"""
        payload = self._make_payload()

        get_responses = [
            MagicMock(status_code=200, json=lambda: {"id": 7}),
            MagicMock(status_code=200, json=lambda: {"object": {"sha": "base_commit"}}),
            MagicMock(status_code=200, json=lambda: {"tree": {"sha": "base_tree"}}),
        ]
        get_iter = iter(get_responses)

        captured_tree_body: list[dict[str, Any]] = []

        def post_side_effect(*args: Any, **kwargs: Any) -> MagicMock:
            url: str = args[0] if args else ""
            body = kwargs.get("json", {})
            if "git/trees" in url:
                captured_tree_body.extend(body.get("tree", []))
                return MagicMock(status_code=201, json=lambda: {"sha": "t_sha"})
            if "git/blobs" in url:
                return MagicMock(status_code=201, json=lambda: {"sha": "b_sha"})
            if "git/commits" in url:
                return MagicMock(status_code=201, json=lambda: {"sha": "c_sha"})
            if "git/refs" in url:
                return MagicMock(status_code=201, json=lambda: {})
            if "pulls" in url:
                return MagicMock(
                    status_code=201,
                    json=lambda: {"html_url": "https://gh.com/p/1", "number": 1},
                )
            if "access_tokens" in url:
                return MagicMock(status_code=201, json=lambda: {"token": "tok"})
            return MagicMock(status_code=200, json=lambda: {})

        with patch("bot.requests.get", side_effect=lambda *a, **kw: next(get_iter)):
            with patch("bot.requests.post", side_effect=post_side_effect):
                execute(payload, "12345", rsa_private_key_pem)

        delete_entries = [e for e in captured_tree_body if e["path"] == "docs/old.md"]
        assert len(delete_entries) == 1
        assert delete_entries[0]["sha"] is None

    def test_no_retry_on_branch_conflict(self, rsa_private_key_pem: str) -> None:
        """ブランチ作成が失敗した場合、リトライせず例外が伝播すること。"""
        payload = self._make_payload()

        get_responses = [
            MagicMock(status_code=200, json=lambda: {"id": 7}),
            MagicMock(status_code=200, json=lambda: {"object": {"sha": "base_commit"}}),
            MagicMock(status_code=200, json=lambda: {"tree": {"sha": "base_tree"}}),
        ]
        get_iter = iter(get_responses)

        branch_call_count = 0

        def post_side_effect(*args: Any, **kwargs: Any) -> MagicMock:
            nonlocal branch_call_count
            url: str = args[0] if args else ""
            if "git/blobs" in url:
                return MagicMock(status_code=201, json=lambda: {"sha": "b_sha"})
            if "git/trees" in url:
                return MagicMock(status_code=201, json=lambda: {"sha": "t_sha"})
            if "git/commits" in url:
                return MagicMock(status_code=201, json=lambda: {"sha": "c_sha"})
            if "git/refs" in url:
                branch_call_count += 1
                mock_resp = MagicMock()
                mock_resp.raise_for_status.side_effect = Exception(
                    "422 Reference already exists"
                )
                return mock_resp
            if "access_tokens" in url:
                return MagicMock(status_code=201, json=lambda: {"token": "tok"})
            return MagicMock(status_code=200, json=lambda: {})

        with patch("bot.requests.get", side_effect=lambda *a, **kw: next(get_iter)):
            with patch("bot.requests.post", side_effect=post_side_effect):
                with pytest.raises(Exception, match="422 Reference already exists"):
                    execute(payload, "12345", rsa_private_key_pem)

        assert branch_call_count == 1  # リトライなし

    def test_content_passed_as_base64_without_decoding(
        self, rsa_private_key_pem: str
    ) -> None:
        """ファイルの content は加工せず BASE64 のまま blob API に渡すこと。"""
        payload = self._make_payload()
        original_b64 = payload["commit"]["files"][0]["content"]

        get_responses = [
            MagicMock(status_code=200, json=lambda: {"id": 7}),
            MagicMock(status_code=200, json=lambda: {"object": {"sha": "base_commit"}}),
            MagicMock(status_code=200, json=lambda: {"tree": {"sha": "base_tree"}}),
        ]
        get_iter = iter(get_responses)

        captured_blob_content: list[str] = []

        def post_side_effect(*args: Any, **kwargs: Any) -> MagicMock:
            url: str = args[0] if args else ""
            body = kwargs.get("json", {})
            if "git/blobs" in url:
                captured_blob_content.append(body.get("content", ""))
                return MagicMock(status_code=201, json=lambda: {"sha": "b_sha"})
            if "git/trees" in url:
                return MagicMock(status_code=201, json=lambda: {"sha": "t_sha"})
            if "git/commits" in url:
                return MagicMock(status_code=201, json=lambda: {"sha": "c_sha"})
            if "git/refs" in url:
                return MagicMock(status_code=201, json=lambda: {})
            if "pulls" in url:
                return MagicMock(
                    status_code=201,
                    json=lambda: {"html_url": "https://gh.com/p/1", "number": 1},
                )
            if "access_tokens" in url:
                return MagicMock(status_code=201, json=lambda: {"token": "tok"})
            return MagicMock(status_code=200, json=lambda: {})

        with patch("bot.requests.get", side_effect=lambda *a, **kw: next(get_iter)):
            with patch("bot.requests.post", side_effect=post_side_effect):
                execute(payload, "12345", rsa_private_key_pem)

        assert len(captured_blob_content) == 1
        # BASE64 デコードせずそのまま渡す
        assert captured_blob_content[0] == original_b64
