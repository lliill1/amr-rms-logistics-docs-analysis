-- Run after canonical prepare, on a dedicated pilot database only.
BEGIN;
LOCK TABLE projects IN SHARE ROW EXCLUSIVE MODE;
INSERT INTO projects (name, description)
SELECT 'DocAnalyzer pilot', 'Shared pilot archive (not project-isolated)'
WHERE NOT EXISTS (SELECT 1 FROM projects WHERE name = 'DocAnalyzer pilot');
DO $$ BEGIN
 IF (SELECT count(*) FROM projects WHERE name = 'DocAnalyzer pilot' AND archived_at IS NULL) <> 1 THEN
   RAISE EXCEPTION 'Expected exactly one active DocAnalyzer pilot project';
 END IF;
END $$;
INSERT INTO roles (code, description) VALUES
 ('pilot_admin', 'Pilot administrator: shared workspace'),
 ('pilot_analyst', 'Pilot analyst: shared workspace')
ON CONFLICT (code) DO NOTHING;
INSERT INTO permissions (code) VALUES ('pilot.workspace.full') ON CONFLICT (code) DO NOTHING;
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r CROSS JOIN permissions p
WHERE r.code IN ('pilot_admin','pilot_analyst') AND p.code = 'pilot.workspace.full'
ON CONFLICT DO NOTHING;
COMMIT;
SELECT id AS pilot_project_id FROM projects WHERE name = 'DocAnalyzer pilot' AND archived_at IS NULL;
