from pathlib import Path
import re
import sys

PROJECT_SKILLS = {
    "agent-orchestration",
    "architecture-guard",
    "backtest-validation",
    "browser-e2e",
    "docker-operations",
    "git-workflow",
    "openspec-workflow",
    "python-quality",
    "quant-research",
    "security-audit",
    "system-acceptance",
    "test-engineering",
}
root = Path(__file__).resolve().parents[1] / ".agents" / "skills"
errors: list[str] = []
all_names: list[str] = []
project_names: set[str] = set()

for skill_dir in sorted(p for p in root.iterdir() if p.is_dir()):
    path = skill_dir / "SKILL.md"
    if not path.is_file():
        errors.append(f"Missing SKILL.md: {path}")
        continue
    text = path.read_text(encoding="utf-8")
    frontmatter = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", text, re.S)
    if not frontmatter:
        errors.append(f"Invalid YAML frontmatter delimiters: {path}")
        continue
    metadata = frontmatter.group(1)
    name_match = re.search(r"(?m)^name:\s*([a-z0-9-]+)\s*$", metadata)
    description_match = re.search(r"(?m)^description:\s*(.+?)\s*$", metadata)
    if not name_match or not description_match:
        errors.append(f"Frontmatter requires name and description: {path}")
        continue
    name = name_match.group(1)
    all_names.append(name)
    if name != skill_dir.name:
        errors.append(f"Folder/name mismatch: {path}")
    if len(description_match.group(1).strip()) < 20:
        errors.append(f"Description too short: {path}")
    if name in PROJECT_SKILLS:
        project_names.add(name)

if len(all_names) != len(set(all_names)):
    errors.append("Duplicate skill names across project and generated OpenSpec Skills")
missing = PROJECT_SKILLS - project_names
extra_project = project_names - PROJECT_SKILLS
if missing:
    errors.append(f"Missing B2.1 project skills: {', '.join(sorted(missing))}")
if extra_project:
    errors.append(f"Unexpected B2.1 project skills: {', '.join(sorted(extra_project))}")

print(f"Skill directories discovered: {len(all_names)} (including generated OpenSpec Skills)")
print(f"B2.1 project skills validated: {len(project_names)}/{len(PROJECT_SKILLS)}")
for name in sorted(project_names):
    print(f"- {name}")
if errors:
    print("\n".join(errors))
    sys.exit(1)
print("Project and generated skill metadata: PASS")
