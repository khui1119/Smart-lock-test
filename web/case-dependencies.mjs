export class CaseDependencyError extends Error {
  constructor(errors) {
    super(errors.join("；"));
    this.name = "CaseDependencyError";
    this.errors = [...errors];
  }
}

export function resolveCaseExecutionPlan(selectedIds, cases, options = {}) {
  const caseMap = new Map((cases || []).map((item) => [String(item.id), item]));
  const requested = [...new Set((selectedIds || []).map(String))];
  const activeSuite = String(options.activeSuite || "");
  const errors = [];
  const included = new Set();
  const visiting = new Set();
  const visited = new Set();

  const include = (caseId, path = []) => {
    const item = caseMap.get(caseId);
    if (!item) {
      errors.push(`用例不存在：${caseId}${path.length ? `（由 ${path.at(-1)} 依赖）` : ""}`);
      return;
    }
    if (activeSuite && Array.isArray(item.suites) && !item.suites.includes(activeSuite)) {
      errors.push(`依赖用例不属于当前模式：${caseId}`);
      return;
    }
    if (visiting.has(caseId)) {
      const cycleStart = path.indexOf(caseId);
      errors.push(`用例依赖形成循环：${[...path.slice(Math.max(0, cycleStart)), caseId].join(" -> ")}`);
      return;
    }
    if (visited.has(caseId)) return;
    visiting.add(caseId);
    for (const dependencyId of item.dependencies || []) {
      include(String(dependencyId), [...path, caseId]);
    }
    visiting.delete(caseId);
    visited.add(caseId);
    included.add(caseId);
  };

  for (const caseId of requested) include(caseId);
  if (errors.length) {
    return { ids: [], autoIncluded: [], errors: [...new Set(errors)] };
  }

  const compareIds = typeof options.compareIds === "function"
    ? options.compareIds
    : (left, right) => {
        const leftOrder = Number(caseMap.get(left)?.runOrder);
        const rightOrder = Number(caseMap.get(right)?.runOrder);
        const orderDifference = (Number.isFinite(leftOrder) ? leftOrder : 99999)
          - (Number.isFinite(rightOrder) ? rightOrder : 99999);
        return orderDifference || left.localeCompare(right);
      };
  const indegree = new Map([...included].map((caseId) => [caseId, 0]));
  const dependents = new Map([...included].map((caseId) => [caseId, []]));
  for (const caseId of included) {
    for (const dependencyId of new Set([...(caseMap.get(caseId)?.dependencies || []), ...(caseMap.get(caseId)?.orderAfter || [])])) {
      if (!included.has(dependencyId)) continue;
      indegree.set(caseId, indegree.get(caseId) + 1);
      dependents.get(dependencyId).push(caseId);
    }
  }

  const ready = [...included].filter((caseId) => indegree.get(caseId) === 0).sort(compareIds);
  const ids = [];
  while (ready.length) {
    const caseId = ready.shift();
    ids.push(caseId);
    for (const dependentId of dependents.get(caseId).sort(compareIds)) {
      indegree.set(dependentId, indegree.get(dependentId) - 1);
      if (indegree.get(dependentId) === 0) {
        ready.push(dependentId);
        ready.sort(compareIds);
      }
    }
  }
  if (ids.length !== included.size) {
    return { ids: [], autoIncluded: [], errors: ["用例依赖形成循环"] };
  }
  return {
    ids,
    autoIncluded: ids.filter((caseId) => !requested.includes(caseId)),
    errors: [],
  };
}

export function failedCaseDependencies(item, outcomes) {
  return [...(item?.dependencies || []), ...(item?.orderAfter || [])].filter((caseId) => outcomes.get(String(caseId)) === false);
}
