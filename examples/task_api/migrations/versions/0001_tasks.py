"""Initial Task API schema."""

from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE users (
            id uuid PRIMARY KEY,
            username varchar(80) NOT NULL UNIQUE,
            password_hash text NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE projects (
            id uuid PRIMARY KEY,
            owner_id uuid NOT NULL REFERENCES users(id),
            name varchar(80) COLLATE "C" NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT projects_owner_name_key UNIQUE (owner_id, name)
        )
    """)
    op.execute("""
        CREATE TABLE memberships (
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            user_id uuid NOT NULL REFERENCES users(id),
            role text NOT NULL CHECK (role IN ('owner', 'editor', 'viewer')),
            PRIMARY KEY (project_id, user_id)
        )
    """)
    op.execute("CREATE INDEX memberships_user_project_idx ON memberships (user_id, project_id)")
    op.execute("""
        CREATE TABLE tasks (
            id uuid PRIMARY KEY,
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            title varchar(120) NOT NULL,
            description varchar(2000),
            priority integer NOT NULL CHECK (priority BETWEEN 1 AND 5),
            status text NOT NULL CHECK (status IN ('todo', 'in_progress', 'done')),
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX tasks_project_order_idx ON tasks (project_id, created_at, id)")


def downgrade() -> None:
    for table in ("tasks", "memberships", "projects", "users"):
        op.drop_table(table)
