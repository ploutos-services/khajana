-- khajana's login owns its database and is no superuser: PostgreSQL lets a superuser past every fence.
CREATE ROLE khajana LOGIN NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE khajana OWNER khajana;
