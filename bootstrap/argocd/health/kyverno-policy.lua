-- Health of a Kyverno ValidatingPolicy (policies.kyverno.io).
-- Kyverno sets status.conditionStatus.ready once the policy compiled and its
-- webhook is configured. A False condition means it will not be enforced.
local hs = {}
hs.status = "Progressing"
hs.message = "Waiting for Kyverno to process the policy"

if obj.status == nil or obj.status.conditionStatus == nil then
  return hs
end

local cs = obj.status.conditionStatus
if cs.ready == true then
  hs.status = "Healthy"
  hs.message = "Policy is ready"
  return hs
end

if cs.conditions ~= nil then
  for _, c in ipairs(cs.conditions) do
    if c.status == "False" then
      hs.status = "Degraded"
      hs.message = (c.type or "Condition") .. ": " .. (c.message or c.reason or "not ready")
      return hs
    end
  end
end

if cs.message ~= nil and cs.message ~= "" then
  hs.message = cs.message
end
return hs
