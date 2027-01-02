-- Atual Peças — catálogo do bot: acessórios, plaquinhas de carga, carcaça/aro,
-- câmeras, lentes, tampas e apelidos de produtos (02/01/2027).
--
-- Escopo: somente banco da stack atual-pecas-basic (container atual-pecas-basic-bd-1).
-- Backup anterior (antes das alterações): /home/backups/atualpecas/bot-produtos-apelidos-20270102/db_backup_bot_produtos.json
-- Documentação: BOT_CATALOGO_APELIDOS_20270102.md
-- Migração idempotente: pode ser reaplicada sem duplicar aliases nem alterar produtos já ajustados.

BEGIN;

-- 1) Habilita no bot categorias de acessórios/descendentes que estavam invisíveis na projeção de Pedidos.
--    IDs conferidos contra o backup db_backup_bot_produtos.json.
UPDATE product_categories SET bot_enabled = TRUE
WHERE id IN (
    '9a9e7231-cf63-4bd4-9d3f-cc54bcd2d73a', -- Acessórios
    '7c1a693b-d5e9-4625-b7fe-18c8cdc0fe7c', -- Cabos e adaptadores
    '6fa9e04a-8daf-43d4-8304-2aba4954c77d', -- Capas e proteção
    '1a7f0cbe-3c9b-4563-8cfe-245927e1e59c', -- Carregadores e fontes
    'd21b50e0-cf43-4aef-8630-7cbe6726c9bd', -- Energia portátil
    'ab21de6b-c3bd-4fbf-bd43-21bc46ae3be4', -- Memória e armazenamento
    'bac4400f-f0dd-41e2-a9d0-4be2040314d5', -- Películas
    'a8942483-b5f7-4528-a425-e82b521f4055', -- Suportes e acessórios veiculares
    '65778509-0796-4626-8ede-d6619ec7d768'  -- caixa som
);

UPDATE order_catalog_category_visibility_overrides SET is_visible = TRUE
WHERE category_id IN (
    '9a9e7231-cf63-4bd4-9d3f-cc54bcd2d73a', -- Acessórios
    '7c1a693b-d5e9-4625-b7fe-18c8cdc0fe7c', -- Cabos e adaptadores
    '6fa9e04a-8daf-43d4-8304-2aba4954c77d', -- Capas e proteção
    '1a7f0cbe-3c9b-4563-8cfe-245927e1e59c', -- Carregadores e fontes
    'd21b50e0-cf43-4aef-8630-7cbe6726c9bd', -- Energia portátil
    'ab21de6b-c3bd-4fbf-bd43-21bc46ae3be4', -- Memória e armazenamento
    'bac4400f-f0dd-41e2-a9d0-4be2040314d5', -- Películas
    'a8942483-b5f7-4528-a425-e82b521f4055', -- Suportes e acessórios veiculares
    '65778509-0796-4626-8ede-d6619ec7d768'  -- caixa som
);

-- 2) Dock de carga vazio/inativo: deixa de roubar os aliases de Subplaca de carga.
UPDATE product_categories
SET active = FALSE, bot_enabled = FALSE
WHERE id = 'a05582ca-0a80-4f8e-8999-8bec8980c825'; -- Dock de carga

-- 3) Normalização (sinônimos de categoria) ajustada para as famílias do pedido.
UPDATE product_categories SET normalization_tags = ARRAY['acessórios', 'acessorios', 'acessorio']::text[]
WHERE id = '9a9e7231-cf63-4bd4-9d3f-cc54bcd2d73a';

UPDATE product_categories SET normalization_tags = ARRAY['cabo para celular', 'cabo de celular', 'cabo de dados para celular', 'cabo USB para celular', 'cabo USB-C para celular', 'cabo tipo C para celular', 'cabo Lightning', 'cabo para iPhone', 'adaptador para celular', 'adaptador USB-C para celular', 'adaptador Lightning para iPhone', 'cabo', 'cabos', 'adaptador', 'adaptadores']::text[]
WHERE id = '7c1a693b-d5e9-4625-b7fe-18c8cdc0fe7c';

UPDATE product_categories SET normalization_tags = ARRAY['capa', 'capinha', 'case', 'capa de celular', 'capa case', 'capa carteira', 'capa flip', 'capa silicone', 'capa antiimpacto', 'capa anti-impacto', 'capa protetora']::text[]
WHERE id = '6fa9e04a-8daf-43d4-8304-2aba4954c77d';

UPDATE product_categories SET normalization_tags = ARRAY['carregador de celular', 'carregadores de celular', 'carregador USB para celular', 'carregador USB-C para celular', 'carregador de tomada para celular', 'fonte de celular', 'fonte USB para celular', 'carregador', 'carregadores', 'carregador de tomada', 'fonte', 'fonte usb']::text[]
WHERE id = '1a7f0cbe-3c9b-4563-8cfe-245927e1e59c';

UPDATE product_categories SET normalization_tags = ARRAY['energia', 'portátil', 'energia portátil', 'energia portatil', 'portatil', 'power bank', 'powerbank', 'carregador portátil', 'carregador portatil', 'carregador de bolso', 'bateria portátil', 'bateria portatil']::text[]
WHERE id = 'd21b50e0-cf43-4aef-8630-7cbe6726c9bd';

UPDATE product_categories SET normalization_tags = ARRAY['película', 'pelicula', 'filme', 'películas', 'peliculas', 'película de vidro', 'pelicula de vidro', 'película 3d', 'pelicula 3d', 'película 5d', 'pelicula 5d', 'película 9d', 'pelicula 9d', 'película privacidade', 'pelicula privacidade', 'película fina', 'pelicula fina']::text[]
WHERE id = 'bac4400f-f0dd-41e2-a9d0-4be2040314d5';

UPDATE product_categories SET normalization_tags = ARRAY['acessórios', 'suportes', 'veiculares', 'suporte']::text[]
WHERE id = 'a8942483-b5f7-4528-a425-e82b521f4055';

UPDATE product_categories SET normalization_tags = ARRAY['caixa', 'som', 'caixa som', 'caixa de som', 'caixa de som bluetooth', 'fone', 'fones', 'fone de ouvido', 'headset', 'speaker', 'adaptador de áudio', 'adaptador p2', 'adaptador tipo c']::text[]
WHERE id = '65778509-0796-4626-8ede-d6619ec7d768';

UPDATE product_categories SET normalization_tags = ARRAY['chassi', 'chassis', 'estrutura', 'estrutura de aparelho', 'estrutura do celular']::text[]
WHERE id = '46a457f5-75d3-4122-b98e-51a9c6730f2c';

UPDATE product_categories SET normalization_tags = ARRAY['aro', 'aros', 'frame', 'moldura', 'frames', 'molduras', 'carcaça', 'carcaças', 'carcaca', 'carcacas', 'carcaça de celular', 'carcaça/aro', 'carcaça aro', 'chassis/aro', 'chassis aro', 'chassi/aro', 'chassi aro', 'aro do celular', 'estrutura', 'estrutura do celular', 'estrutura de celular']::text[]
WHERE id = '00104a62-c30d-43a2-9eb2-60cdb06cf8a4';

UPDATE product_categories SET normalization_tags = ARRAY['cameras', 'camera', 'camara', 'câmera', 'câmeras']::text[]
WHERE id = '885f2212-3b14-412c-ae46-cfe4329c0068';

UPDATE product_categories SET normalization_tags = ARRAY['camera frontal', 'camera selfie', 'selfie', 'camera da frente', 'camara frontal', 'cam frontal', 'câmera frontal', 'camera dianteira']::text[]
WHERE id = '10bc5baf-e88c-4461-88e1-50969eacf6f2';

UPDATE product_categories SET normalization_tags = ARRAY['camera traseira', 'camera de tras', 'camara traseira', 'cam traseira', 'câmera traseira', 'camera traseira principal', 'camera de trás']::text[]
WHERE id = '4316631b-87ff-47d9-acdb-98ba88e1294c';

UPDATE product_categories SET normalization_tags = ARRAY['lente', 'lente de camera', 'vidro de camera', 'vidro da camera', 'lentes', 'lente de câmera', 'lente da camera', 'lente da câmera', 'lente camera', 'vidro de câmera', 'vidro da câmera', 'vidro camera', 'lente de celular', 'lente traseira', 'lente frontal', 'lente de camera traseira', 'lente de câmera traseira', 'protetor de camera', 'protetor de câmera', 'pelicula de camera', 'película de câmera']::text[]
WHERE id = '9e484c55-3de2-446e-8597-34605dbd91f5';

UPDATE product_categories SET normalization_tags = ARRAY['tampa', 'tampas', 'tampa traseira', 'tampas traseiras', 'tampa de celular', 'tampa traseira de celular', 'carcaça traseira', 'carcaca traseira', 'vidro traseiro', 'traseira do celular']::text[]
WHERE id = '2384dff2-bbbf-4026-9f48-b1f9c2d9b62e';

-- 4) Produtos ativos de Acessórios e descendentes sem rótulo de disponibilidade
--    passam a ter "Disponível" (956 produtos; 13 inativos permanecem sem rótulo).
WITH RECURSIVE arvore_acessorios AS (
    SELECT id FROM product_categories WHERE id = '9a9e7231-cf63-4bd4-9d3f-cc54bcd2d73a'
    UNION ALL
    SELECT filha.id
    FROM product_categories filha
    JOIN arvore_acessorios pai ON filha.parent_id = pai.id
)
UPDATE products p
SET availability_label = 'Disponível'
WHERE p.category_id IN (SELECT id FROM arvore_acessorios)
  AND p.active = TRUE
  AND p.availability_label IS NULL;

COMMIT;
