-- Health of an Argo CD Application, as seen by its parent (app-of-apps).
-- Mirrors the child's own health so a parent sync wave waits for it.
-- Before the controller has reconciled the child there is no status yet,
-- which counts as Progressing rather than Healthy.
local hs = {}
hs.status = "Progressing"
hs.message = "Waiting for the application to report health"

if obj.status ~= nil and obj.status.health ~= nil and obj.status.health.status ~= nil then
  hs.status = obj.status.health.status
  if obj.status.health.message ~= nil and obj.status.health.message ~= "" then
    hs.message = obj.status.health.message
  else
    hs.message = "Application is " .. obj.status.health.status
  end
end

return hs
