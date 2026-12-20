#!/usr/bin/env bash
set -euo pipefail

installer="${CODEX_HOME:-$HOME/.codex}/skills/.system/skill-installer/scripts/install-skill-from-github.py"
cd "$(dirname "$0")/.."
dest=.agents/vendor
install_group() {
    local repo=$1 ref=$2
    shift 2
    local paths=() path
    for path in "$@"; do
        if [[ ! -f "$dest/${path##*/}/SKILL.md" ]]; then
            paths+=("$path")
        fi
    done
    if (( ! ${#paths[@]} )); then return; fi
    python3 "$installer" --method download --dest "$dest" --repo "$repo" --ref "$ref" --path "${paths[@]}"
}

install_group obra/superpowers 522986dabe61efd8bee711a6ffe30df679cf6195 \
    skills/{brainstorming,writing-plans,test-driven-development,systematic-debugging,requesting-code-review,receiving-code-review,verification-before-completion}
install_group openai/skills 49f948faa9258a0c61caceaf225e179651397431 \
    skills/.curated/{security-best-practices,security-threat-model,gh-fix-ci}
install_group trailofbits/skills c8b882174a4a67ef0ff56ea9eb1f02fd62e764e5 \
    plugins/differential-review/skills/differential-review \
    plugins/variant-analysis/skills/variant-analysis \
    plugins/property-based-testing/skills/property-based-testing
install_group supabase/agent-skills c9be0e931b7930f7d02126d04774d904c381e7d7 skills/supabase-postgres-best-practices
install_group vercel-labs/agent-skills 18e8440f8e9eebe072fe1617bf19af957e942a97 skills/{react-best-practices,web-design-guidelines}
install_group anthropics/skills c82f95bc9d46711013adb11f692bcd915f559ce0 skills/{frontend-design,webapp-testing}
install_group fastapi/fastapi 48f3584d8bf2326e26b5ccd4fc26156a49e6937b fastapi/.agents/skills/fastapi
