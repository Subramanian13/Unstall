#!/bin/sh
# Run from the checked-out workspace. All mutations use the fixed demo project.
set -eu
cd "$(dirname "$0")/.."
export UNSTALL_FRONTEND_PORT=18605 UNSTALL_API_PORT=18600 UNSTALL_RECRUITMENT_PORT=18601 UNSTALL_COMMUNICATION_PORT=18602
export UNSTALL_CALENDAR_PORT=18603 UNSTALL_KNOWLEDGE_PORT=18604
export UNSTALL_MONITOR_ENABLED=0 UNSTALL_MONITOR_MODEL=0 UNSTALL_TEST_FAULTS=0
export UNSTALL_FOLLOWUP_MODEL="${UNSTALL_FOLLOWUP_MODEL:-0}"
compose() { docker compose -p unstall-demo -f docker-compose.yml -f docker-compose.demo.yml "$@"; }
case "${1:-}" in
    start) compose up -d --build --wait --wait-timeout 100 ;;
    status) compose ps ;;
    migrate) compose run --rm --no-deps migrate ;;
    seed) compose run --rm --no-deps seed ;;
    stop) compose stop ;;
    exec)
        shift
        compose exec -T api "$@"
        ;;
    reset)
        [ "${2:-}" = "--delete-demo-data" ] || { echo "Pass --delete-demo-data to reset the demo stack." >&2; exit 2; }
        endpoint=${DOCKER_HOST:-$(docker context inspect --format '{{.Endpoints.docker.Host}}')}
        case "$endpoint" in
            unix:///*) ;;
            *) echo "Reset requires a local Unix Docker endpoint." >&2; exit 2 ;;
        esac
        volume=unstall-demo_sandbox-db
        # Check ownership even if the associated containers have already been removed.
        owner=$(docker volume inspect --format '{{index .Labels "com.docker.compose.project"}} {{index .Labels "com.docker.compose.volume"}}' "$volume")
        [ "$owner" = "unstall-demo sandbox-db" ] || { echo "Unexpected demo volume labels." >&2; exit 2; }
        compose down --volumes
        compose up -d --build --wait --wait-timeout 100
        ;;
    *) echo "Usage: sh scripts/demo_compose.sh {start|status|migrate|seed|stop|exec|reset --delete-demo-data}" >&2; exit 2 ;;
esac
