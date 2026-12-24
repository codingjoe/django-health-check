"""Tests for Redis health check."""

from unittest import mock

import fakeredis
import fakeredis.aioredis
import pytest

pytest.importorskip("redis")

from redis.exceptions import TimeoutError as RedisTimeoutError

from health_check.contrib.redis import Redis as RedisHealthCheck
from health_check.exceptions import ServiceUnavailable


class UnknownClient:
    """Redis client stub without connection metadata."""


class TestRedis:
    """Test Redis health check."""

    @pytest.mark.asyncio
    async def test_redis__ok(self):
        """Ping Redis successfully when using client_factory parameter."""
        check = RedisHealthCheck(client_factory=fakeredis.aioredis.FakeRedis)
        result = await check.get_result()
        assert result.error is None

    @pytest.mark.asyncio
    async def test_redis__connection_refused(self):
        """Raise ServiceUnavailable when connection is refused."""
        client = fakeredis.aioredis.FakeRedis()

        with mock.patch.object(
            client, "ping", side_effect=ConnectionRefusedError("refused")
        ):
            result = await RedisHealthCheck(client_factory=lambda: client).get_result()

        assert isinstance(result.error, ServiceUnavailable)
        assert str(result.error) == (
            "Unavailable: Unable to connect to Redis: Connection was refused."
        )

    @pytest.mark.asyncio
    async def test_redis__timeout(self):
        """Raise ServiceUnavailable when connection times out."""
        client = fakeredis.aioredis.FakeRedis()

        with mock.patch.object(
            client, "ping", side_effect=RedisTimeoutError("timeout")
        ):
            result = await RedisHealthCheck(client_factory=lambda: client).get_result()

        assert isinstance(result.error, ServiceUnavailable)
        assert str(result.error) == "Unavailable: Unable to connect to Redis: Timeout."

    @pytest.mark.asyncio
    async def test_redis__connection_error(self):
        """Raise ServiceUnavailable when connection fails."""
        server = fakeredis.FakeServer()
        server.connected = False

        check = RedisHealthCheck(
            client_factory=lambda: fakeredis.aioredis.FakeRedis(server=server)
        )
        result = await check.get_result()

        assert isinstance(result.error, ServiceUnavailable)
        assert str(result.error) == (
            "Unavailable: Unable to connect to Redis: Connection Error"
        )

    @pytest.mark.asyncio
    async def test_redis__client_deprecated(self):
        """Verify DeprecationWarning is raised when using client parameter."""
        with pytest.warns(
            DeprecationWarning, match="client.*deprecated.*client_factory"
        ):
            check = RedisHealthCheck(client=fakeredis.aioredis.FakeRedis())

        result = await check.get_result()
        assert result.error is None

    @pytest.mark.asyncio
    async def test_redis__factory_called_for_each_result(self):
        """Verify client_factory is called for each result."""
        call_count = 0
        created_clients = []

        def factory():
            nonlocal call_count
            call_count += 1
            client = fakeredis.aioredis.FakeRedis()
            created_clients.append(client)
            return client

        check = RedisHealthCheck(client_factory=factory)
        # Factory should not be called eagerly during initialization
        assert call_count == 0, "Factory should not be called during initialization"

        # Each request should use a newly created client
        result1 = await check.get_result()
        assert result1.error is None
        assert call_count == 1, "Factory should be called once for first request"

        result2 = await check.get_result()
        assert result2.error is None
        assert call_count == 2, "Factory should be called again for second request"

        assert created_clients[0] is not created_clients[1], (
            "Each request should create a distinct client"
        )

    @pytest.mark.asyncio
    async def test_redis__client_not_closed_when_user_provided(self):
        """Verify user-provided client is NOT closed by health check."""
        client = fakeredis.aioredis.FakeRedis()

        with pytest.warns(
            DeprecationWarning, match="The `client` argument is deprecated"
        ):
            check = RedisHealthCheck(client=client)
        with mock.patch.object(client, "aclose") as aclose:
            result = await check.get_result()

        assert result.error is None
        # User is responsible for closing their own client
        aclose.assert_not_called()

    @pytest.mark.asyncio
    async def test_redis__validation_both_params(self):
        """Verify error when both client and client_factory are provided."""
        client = fakeredis.aioredis.FakeRedis()
        with pytest.raises(
            ValueError, match="Provide exactly one of `client` or `client_factory`"
        ):
            RedisHealthCheck(client=client, client_factory=lambda: client)

    @pytest.mark.asyncio
    async def test_redis__validation_neither_param(self):
        """Verify error when neither client nor client_factory is provided."""
        with pytest.raises(
            ValueError, match="You must provide either `client`.*or `client_factory`"
        ):
            RedisHealthCheck()

    def test_redis__repr_standard_client(self):
        """Verify repr includes host and db for a standard Redis client."""
        # https://github.com/codingjoe/django-health-check/issues/659
        from redis.asyncio import Redis as RedisClient

        check = RedisHealthCheck(
            client_factory=lambda: RedisClient(host="myhost", port=6379, db=2)
        )
        assert repr(check) == "Redis(db=2, host='myhost', port=6379)"

    def test_redis__repr_from_url(self):
        """Verify repr includes host and db when client is created via from_url."""
        from redis.asyncio import Redis as RedisClient

        check = RedisHealthCheck(
            client_factory=lambda: RedisClient.from_url(
                "redis://cache.example.com:6379/3"
            )
        )
        assert "host='cache.example.com'" in repr(check), (
            "repr should include the host from the Redis URL"
        )
        assert "db=3" in repr(check), "repr should include the db from the Redis URL"

    def test_redis__repr_deprecated_client(self):
        """Verify repr includes host and db when using deprecated client parameter."""
        from redis.asyncio import Redis as RedisClient

        with pytest.warns(
            DeprecationWarning, match="The `client` argument is deprecated"
        ):
            check = RedisHealthCheck(
                client=RedisClient(host="oldhost", port=6379, db=5)
            )
        assert "host='oldhost'" in repr(check), (
            "repr should include the host from the deprecated client"
        )
        assert "db=5" in repr(check), (
            "repr should include the db from the deprecated client"
        )

    def test_redis__repr_sentinel_client(self):
        """Verify repr falls back gracefully for Sentinel clients without host/db."""
        from redis.asyncio import Sentinel

        check = RedisHealthCheck(
            client_factory=lambda: Sentinel([("localhost", 26379)]).master_for(
                "mymaster"
            )
        )
        # Sentinel clients don't expose host/db in connection_pool.connection_kwargs
        # __repr__ should fall back to the default dataclass repr without raising
        assert repr(check) == "Redis()"

    def test_redis__repr_cluster_client(self):
        """Verify repr includes startup node hosts for RedisCluster clients."""
        from redis.asyncio import RedisCluster
        from redis.asyncio.cluster import ClusterNode

        check = RedisHealthCheck(
            client_factory=lambda: RedisCluster(
                startup_nodes=[ClusterNode("node1", 7000), ClusterNode("node2", 7001)]
            )
        )
        assert "node1:7000" in repr(check), (
            "repr should include the first cluster node host:port"
        )
        assert "node2:7001" in repr(check), (
            "repr should include the second cluster node host:port"
        )

    def test_redis__unknown_client_fallback(self):
        """Fall back to the base repr and labels for a client without connection metadata."""
        check = RedisHealthCheck(client_factory=UnknownClient)
        assert repr(check) == "Redis()"
        assert check.labels == {"check": "Redis"}

    def test_redis__repr_excludes_password(self):
        """Verify repr never leaks passwords for standard Redis clients."""
        from redis.asyncio import Redis as RedisClient

        check = RedisHealthCheck(
            client_factory=lambda: RedisClient(
                host="myhost",
                port=6379,
                db=0,
                password="supersecret",
            )
        )
        assert "supersecret" not in repr(check), (
            "repr must never expose the Redis password"
        )

    def test_redis__repr_excludes_password_from_url(self):
        """Verify repr never leaks passwords embedded in a Redis URL."""
        from redis.asyncio import Redis as RedisClient

        check = RedisHealthCheck(
            client_factory=lambda: RedisClient.from_url(
                "redis://admin:supersecret@cache.example.com:6379/3"
            )
        )
        result = repr(check)
        assert "supersecret" not in result, (
            "repr must never expose the password from a Redis URL"
        )
        assert "admin" not in result, (
            "repr must never expose the username from a Redis URL"
        )

    def test_redis__repr_excludes_cluster_password(self):
        """Verify repr never leaks passwords for RedisCluster clients."""
        from redis.asyncio import RedisCluster
        from redis.asyncio.cluster import ClusterNode

        check = RedisHealthCheck(
            client_factory=lambda: RedisCluster(
                startup_nodes=[ClusterNode("node1", 7000)],
                password="clusterpass",
                username="clusteruser",
            )
        )
        result = repr(check)
        assert "clusterpass" not in result, (
            "repr must never expose the cluster password"
        )
        assert "clusteruser" not in result, (
            "repr must never expose the cluster username"
        )

    def test_redis__labels_standard_client(self):
        """Labels include host, port and db for distinct OpenMetrics samples."""
        from redis.asyncio import Redis as RedisClient

        check = RedisHealthCheck(
            client_factory=lambda: RedisClient(host="myhost", port=6379, db=2)
        )
        assert check.labels == {
            "check": "Redis",
            "host": "myhost",
            "port": "6379",
            "db": "2",
        }

    def test_redis__labels_distinct_across_clients(self):
        """Multiple Redis checks with different connections produce distinct labels."""
        from redis.asyncio import Redis as RedisClient

        channels = RedisHealthCheck(
            client_factory=lambda: RedisClient.from_url("redis://cache:6379/0")
        )
        constance = RedisHealthCheck(
            client_factory=lambda: RedisClient.from_url("redis://broker:6379/1")
        )
        assert channels.labels != constance.labels
        assert channels.labels["host"] == "cache"
        assert constance.labels["host"] == "broker"

    def test_redis__labels_cluster_client(self):
        """Labels include cluster node hosts for RedisCluster clients."""
        from redis.asyncio import RedisCluster
        from redis.asyncio.cluster import ClusterNode

        check = RedisHealthCheck(
            client_factory=lambda: RedisCluster(
                startup_nodes=[ClusterNode("node1", 7000), ClusterNode("node2", 7001)]
            )
        )
        assert check.labels["check"] == "Redis"
        assert "node1:7000" in check.labels["hosts"]
        assert "node2:7001" in check.labels["hosts"]

    def test_redis__labels_excludes_password(self):
        """Labels never leak passwords."""
        from redis.asyncio import Redis as RedisClient

        check = RedisHealthCheck(
            client_factory=lambda: RedisClient(
                host="myhost",
                port=6379,
                db=0,
                password="supersecret",
            )
        )
        assert "supersecret" not in str(check.labels)

    def test_redis__labels_sentinel_fallback(self):
        """Labels fall back to the base check name for Sentinel clients."""
        from redis.asyncio import Sentinel

        check = RedisHealthCheck(
            client_factory=lambda: Sentinel([("localhost", 26379)]).master_for(
                "mymaster"
            )
        )
        assert check.labels == {"check": "Redis"}

    @pytest.mark.integration
    @pytest.mark.asyncio
    async def test_redis__real_connection(self, redis_url):
        """Ping a real Redis server."""
        from redis.asyncio import Redis as RedisClient

        check = RedisHealthCheck(client_factory=lambda: RedisClient.from_url(redis_url))
        result = await check.get_result()
        assert result.error is None

    @pytest.mark.integration
    @pytest.mark.asyncio
    async def test_redis__real_sentinel(self, redis_sentinel):
        """Ping a real Redis Sentinel."""
        from redis.asyncio import Sentinel

        sentinel_nodes, service_name = redis_sentinel

        def factory():
            sentinel = Sentinel(sentinel_nodes, force_master_ip="localhost")
            return sentinel.master_for(service_name)

        check = RedisHealthCheck(client_factory=factory)
        result = await check.get_result()
        assert result.error is None
