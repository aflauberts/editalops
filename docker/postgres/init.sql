-- Executado apenas na primeira inicialização do volume.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS unaccent;

-- Banco separado para o Langfuse (perfil "observability").
CREATE DATABASE langfuse OWNER editalops;
