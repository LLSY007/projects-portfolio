"""把诊断、证据、缺失信息和计划整理为临床问题驱动的审核矩阵。"""


def build_clinical_problem_matrix(output, evidence_assessment=None):
    assessment = {
        row["diagnosis"]: row for row in (evidence_assessment or [])
    }
    missing = {row["id"]: row for row in output["missing"]}
    problems = []
    linked_plan_ids = set()
    for index, diagnosis in enumerate(output["diagnoses"], 1):
        diagnosis_facts = set(
            diagnosis["evidence_fact_ids"] + diagnosis["opposing_fact_ids"]
        )
        diagnosis_missing = set(diagnosis["limitations_missing_ids"])
        plan_ids = []
        for plan_index, plan in enumerate(output["plans"], 1):
            plan_id = f"PL{plan_index}"
            rationale = set(plan["rationale_fact_ids"])
            blocked = set(plan["blocked_by_missing_ids"])
            if rationale & diagnosis_facts or blocked & diagnosis_missing:
                plan_ids.append(plan_id)
                linked_plan_ids.add(plan_id)
        evidence = assessment.get(diagnosis["name"], {})
        problems.append({
            "problem_id": f"CP{index}",
            "diagnosis": diagnosis["name"],
            "level": diagnosis["level"],
            "evidence_status": evidence.get("status", "not_assessed"),
            "evidence_fact_ids": diagnosis["evidence_fact_ids"],
            "opposing_fact_ids": diagnosis["opposing_fact_ids"],
            "missing_information": [
                {
                    "id": identifier,
                    "field": missing[identifier]["field"],
                    "status": missing[identifier]["status"],
                }
                for identifier in diagnosis["limitations_missing_ids"]
                if identifier in missing
            ],
            "reasoning": diagnosis["reasoning"],
            "plan_ids": plan_ids,
            "has_linked_plan": bool(plan_ids),
        })
    all_plan_ids = {f"PL{index}" for index in range(1, len(output["plans"]) + 1)}
    return {
        "version": "0.1",
        "problems": problems,
        "unlinked_plan_ids": sorted(all_plan_ids - linked_plan_ids),
        "coverage": {
            "problems": len(problems),
            "problems_with_plan": sum(row["has_linked_plan"] for row in problems),
            "plans": len(all_plan_ids),
            "unlinked_plans": len(all_plan_ids - linked_plan_ids),
        },
    }
