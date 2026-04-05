"""
Kubernetes log fetching for local Minikube clusters.

Uses the official kubernetes Python client against ~/.kube/config (or a
custom kubeconfig path).  Mirrors the same public interface as the original
Azure Monitor version so no other file needs to change.

Pod matching: any pod whose name *contains* `pod_name` is included.
Per-container logs are fetched separately and merged, with timestamps.
For CrashLoopBackOff pods the previous container's logs are also collected.
"""

import logging
import re

from kubernetes import client as k8s_client
from kubernetes import config as k8s_config
from kubernetes.client.rest import ApiException

from config.settings import settings

logger = logging.getLogger(__name__)

# Lines matching any of these patterns are considered "relevant"
_RELEVANCE_PATTERNS: list[re.Pattern] = [
    re.compile(r"(?i)(error|exception|traceback|panic|fatal)"),
    re.compile(r"(?i)(oomkilled|crashloopbackoff|imagepullbackoff|errimagepull)"),
    re.compile(r"(?i)(failed|failure|timeout|refused|unreachable)"),
    re.compile(r"(?i)(warning.*critical|critical.*warning)"),
    re.compile(r"(?i)(killed|evicted|pending|unschedulable)"),
    re.compile(r"(?i)(out of memory|resource exhausted|quota exceeded)"),
]


def _is_relevant(line: str) -> bool:
    return any(p.search(line) for p in _RELEVANCE_PATTERNS)


def _truncate(lines: list[str], max_lines: int, max_chars: int) -> str:
    selected = lines[:max_lines]
    text = "\n".join(selected)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n... [truncated — log exceeds size limit]"
    return text


def _load_kubeconfig() -> None:
    """Load kubeconfig, choosing context from settings."""
    cfg_file = settings.k8s_kubeconfig or None          # None → default ~/.kube/config
    ctx      = settings.k8s_context or None             # None → active context

    try:
        k8s_config.load_kube_config(config_file=cfg_file, context=ctx)
        logger.debug("[K8sLogs] kubeconfig loaded  context=%r", ctx or "(active)")
    except k8s_config.config_exception.ConfigException as exc:
        raise RuntimeError(f"Failed to load kubeconfig: {exc}") from exc


def _is_crashlooping(pod) -> bool:
    """Return True if any container in the pod is in CrashLoopBackOff."""
    for cs in pod.status.container_statuses or []:
        waiting = cs.state.waiting
        if waiting and waiting.reason in ("CrashLoopBackOff", "Error"):
            return True
    return False


def _fetch_container_logs(
    v1: k8s_client.CoreV1Api,
    pod_name: str,
    namespace: str,
    container: str,
    since_seconds: int,
    previous: bool = False,
) -> list[str]:
    """
    Fetch raw log lines for a single container.

    Returns a list of formatted strings: "[pod/container] <line>"
    Empty on any API error (errors are logged as warnings, not raised).
    """
    label = f"{pod_name}/{container}" + (" [prev]" if previous else "")
    try:
        raw: str = v1.read_namespaced_pod_log(
            name=pod_name,
            namespace=namespace,
            container=container,
            since_seconds=since_seconds,
            timestamps=True,
            tail_lines=settings.max_log_lines * 3,
            previous=previous,
        )
    except ApiException as exc:
        if exc.status == 400 and previous:
            # No previous container — normal for first-run pods
            return []
        logger.warning("[K8sLogs] ApiException for %s: %s %s", label, exc.status, exc.reason)
        return []
    except Exception as exc:
        logger.warning("[K8sLogs] Error fetching logs for %s: %s", label, exc)
        return []

    lines = []
    for line in raw.splitlines():
        if line.strip():
            lines.append(f"[{label}] {line}")
    return lines


def fetch_aks_logs(pod_name: str, minutes: int = 30) -> dict:
    """
    Fetch and filter Kubernetes container logs from the Minikube cluster.

    Finds all pods whose name contains `pod_name` in the configured namespace,
    collects logs from every container (plus previous-container logs for
    crash-looping pods), and returns only the relevant error/warning lines.

    Args:
        pod_name: Full or partial pod name to search for.
        minutes:  Look-back window in minutes (converted to since_seconds).

    Returns:
        {
            "success": bool,
            "logs": str,          # filtered, truncated log text
            "line_count": int,    # relevant lines found
            "pod_name": str,
            "minutes": int,
            "pods_found": int,    # how many pods matched
            "error": str,         # only present on failure
        }
    """
    logger.info("[K8sLogs] Fetching logs  pod=%r  namespace=%r  last %dm",
                pod_name, settings.k8s_namespace, minutes)

    try:
        _load_kubeconfig()
        v1 = k8s_client.CoreV1Api()

        # ── Discover matching pods ────────────────────────────────────────────
        pod_list = v1.list_namespaced_pod(namespace=settings.k8s_namespace)
        matching = [p for p in pod_list.items if pod_name in p.metadata.name]

        if not matching:
            logger.warning("[K8sLogs] No pods found matching %r in namespace %r",
                           pod_name, settings.k8s_namespace)
            return {
                "success":    True,
                "logs":       f"No pods found matching '{pod_name}' in namespace '{settings.k8s_namespace}'.",
                "line_count": 0,
                "pod_name":   pod_name,
                "minutes":    minutes,
                "pods_found": 0,
            }

        logger.info("[K8sLogs] Found %d matching pod(s): %s",
                    len(matching), [p.metadata.name for p in matching])

        since_seconds = minutes * 60
        raw_lines: list[str] = []

        # ── Collect logs from every container in every matching pod ───────────
        for pod in matching:
            real_name  = pod.metadata.name
            namespace  = pod.metadata.namespace or settings.k8s_namespace
            containers = [c.name for c in (pod.spec.containers or [])]
            crashloop  = _is_crashlooping(pod)

            for container in containers:
                # Current logs
                raw_lines.extend(
                    _fetch_container_logs(v1, real_name, namespace, container,
                                         since_seconds, previous=False)
                )
                # Previous-container logs for CrashLoopBackOff — often the most useful
                if crashloop:
                    prev_lines = _fetch_container_logs(v1, real_name, namespace, container,
                                                       since_seconds, previous=True)
                    if prev_lines:
                        raw_lines.append(f"[{real_name}/{container}] --- previous container logs ---")
                        raw_lines.extend(prev_lines)

        # ── Filter to relevant lines ──────────────────────────────────────────
        relevant = [ln for ln in raw_lines if _is_relevant(ln)]

        if not relevant:
            logger.info("[K8sLogs] No relevant lines found for pod=%r", pod_name)
            return {
                "success":    True,
                "logs":       f"No error/warning logs found for pods matching '{pod_name}' in the last {minutes} minutes.",
                "line_count": 0,
                "pod_name":   pod_name,
                "minutes":    minutes,
                "pods_found": len(matching),
            }

        log_text = _truncate(relevant, settings.max_log_lines, settings.max_log_chars)
        logger.info("[K8sLogs] Returning %d relevant lines from %d pod(s)",
                    len(relevant), len(matching))

        return {
            "success":    True,
            "logs":       log_text,
            "line_count": len(relevant),
            "pod_name":   pod_name,
            "minutes":    minutes,
            "pods_found": len(matching),
        }

    except Exception as exc:
        logger.exception("[K8sLogs] Unexpected error for pod=%r: %s", pod_name, exc)
        return {
            "success":    False,
            "error":      str(exc),
            "logs":       "",
            "line_count": 0,
            "pod_name":   pod_name,
            "minutes":    minutes,
        }
