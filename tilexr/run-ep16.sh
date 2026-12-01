set -eo pipefail
export LC_ALL=C
revision=$1
run_dir=$2
base_rank=$3
bootstrap=$4
attempt=$5
shape=$6
run_log="$run_dir/$attempt"
umask 077
mkdir "$run_log"
cd "$run_dir/src"
test "$(git rev-parse HEAD)" = "$revision"

for env_file in "${ASCEND_HOME_PATH:-/nonexistent}/set_env.sh" /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh /usr/local/Ascend/cann/set_env.sh; do
    if [[ -r "$env_file" ]]; then
        source "$env_file" >"$run_log/environment.log" 2>&1
        break
    fi
done
source scripts/common_env.sh >>"$run_log/environment.log" 2>&1
export TILEXR_COMM_ID="$bootstrap"
export TILEXR_ENABLE_UDMA=1
export TILEXR_UDMA_SHARED_QP_COUNT=16
export TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT=8
export ASCEND_PROCESS_LOG_PATH="$run_log/plog"
mkdir -p "$ASCEND_PROCESS_LOG_PATH"
case "$shape" in
    routed) shape_args=(--tokens 769 --hidden 256 --topk 4 --experts 64 --chunk 128 --splits 2) ;;
    small) shape_args=(--tokens 33 --hidden 256 --topk 4 --chunk 16 --splits 2) ;;
    *) exit 2 ;;
esac
pids=()
cancel() {
    if (( ${#pids[@]} )); then kill -TERM "${pids[@]}" 2>/dev/null || true; fi
    wait || true
    exit 143
}
trap cancel TERM INT HUP
for dev in {0..7}; do
    rank=$((base_rank + dev))
    timeout --kill-after=8 125 "$run_dir/install/bin/tilexr_combine_ht_test" \
        --mode pipeline --world 16 --rank "$rank" --device "$dev" --domain 209 \
        "${shape_args[@]}" --iterations 3 --intra-cores 4 --inter-cores 8 --peer-slots 1 \
        --port0-jetties 1 --port1-jetties 1 --reducers 8 --final-blocks 3 --final-reduce-pipeline 1 \
        </dev/null >"$run_log/rank-$rank.log" 2>&1 &
    pids+=("$!")
done
printf 'launched=%s\n' "${#pids[@]}"
for dev in {0..7}; do
    rank=$((base_rank + dev))
    rc=0
    wait "${pids[$dev]}" || rc=$?
    printf 'rank_exit=%s,%s\n' "$rank" "$rc"
    awk '/^world=16 rank=[0-9]+ mode=pipeline round=[0-9]+ / && /correctness=pass$/ {print}' "$run_log/rank-$rank.log"
    if (( rc != 0 )); then
        awk -v rank="$rank" '
            BEGIN {IGNORECASE=1}
            /507035|507011|507015/ {print "rank_issue=" rank ",acl_runtime"; exit}
            /^communicator([ :]|$)/ {print "rank_issue=" rank ",communicator"; exit}
            /^workspace registration([ :]|$)/ {print "rank_issue=" rank ",workspace_registration"; exit}
            /^pipeline completion([ :]|$)/ {print "rank_issue=" rank ",pipeline_completion"; exit}
            /^pipeline output([ :]|$)/ {print "rank_issue=" rank ",pipeline_output"; exit}
            /^pipeline stage status([ :]|$)/ {print "rank_issue=" rank ",pipeline_stage_status"; exit}
            /^returned payload([ :]|$)/ {print "rank_issue=" rank ",returned_payload"; exit}
            ' "$run_log/rank-$rank.log"
    fi
done
