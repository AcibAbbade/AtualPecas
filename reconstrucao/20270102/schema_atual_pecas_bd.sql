--
-- PostgreSQL database dump
--


-- Dumped from database version 16.15
-- Dumped by pg_dump version 16.15

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: catalog; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA catalog;


--
-- Name: device_registry; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA device_registry;


--
-- Name: ops; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA ops;


--
-- Name: purchasing; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA purchasing;


--
-- Name: sales; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA sales;


--
-- Name: staging; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA staging;


--
-- Name: pg_trgm; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;


--
-- Name: pgcrypto; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;


--
-- Name: tp_produto_unificado; Type: TYPE; Schema: catalog; Owner: -
--

CREATE TYPE catalog.tp_produto_unificado AS (
	grupo text,
	nome text,
	modelos text,
	acabamento text,
	categoria text
);


--
-- Name: bot_model_code_map(); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.bot_model_code_map() RETURNS TABLE(origem text, texto_modelo text, codigo text, marca text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'catalog'
    AS $$
    SELECT origem, texto_modelo, codigo, marca
    FROM (
        SELECT
            'inventory'::text AS origem,
            i.commercial_model AS texto_modelo,
            btrim(split_part(i.technical_model_codes, ';', 1)) AS codigo,
            i.public_brand_name AS marca
        FROM catalog.model_normalization_inventory i
        WHERE i.technical_model_codes IS NOT NULL
          AND btrim(i.technical_model_codes) <> ''
          AND lower(btrim(i.technical_model_codes))
              NOT IN ('não localizado', 'nao localizado')

        UNION ALL

        SELECT
            'lookup'::text,
            l.model_key,
            l.code,
            NULL::text
        FROM catalog.manufacturer_code_lookup l
        -- Chaves puramente numéricas são genéricas (ex.: "12") e vazam marca.
        WHERE l.model_key ~ '[a-z]{3}'
    ) mapa
    ORDER BY (origem = 'inventory') DESC, texto_modelo
$$;


--
-- Name: bot_product_names(); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.bot_product_names() RETURNS TABLE(id uuid, nome text)
    LANGUAGE sql SECURITY DEFINER
    SET search_path TO 'public', 'catalog'
    AS $$
    SELECT p.id, p.name::text
    FROM public.products p
$$;


--
-- Name: bot_product_suppliers(); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.bot_product_suppliers() RETURNS TABLE(id uuid, fornecedores text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'catalog'
    AS $$
    SELECT p.id,
           COALESCE(string_agg(DISTINCT upper(v.nome), ' / ' ORDER BY upper(v.nome)), '')
      FROM public.products p
      LEFT JOIN (
          SELECT ps.product_id AS product_id, s.name AS nome
            FROM public.product_suppliers ps
            JOIN public.suppliers s ON s.id=ps.supplier_id
          UNION
          SELECT p2.id, s2.name
            FROM public.products p2
            JOIN public.quality_suppliers qs ON qs.quality_id=p2.quality_level_id
            JOIN public.suppliers s2 ON s2.id=qs.supplier_id
      ) v ON v.product_id=p.id
     WHERE p.active
     GROUP BY p.id
$$;


--
-- Name: bot_product_visible(uuid); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.bot_product_visible(p_product_id uuid) RETURNS boolean
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'catalog'
    AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.bot_catalog_visibility_rules WHERE enabled) THEN
        RETURN TRUE;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.bot_catalog_visibility_rules
        WHERE enabled AND (dimension IS DISTINCT FROM 'product' OR mode IS DISTINCT FROM 'exclude')
    ) THEN
        RETURN NOT EXISTS (
            SELECT 1 FROM public.bot_catalog_visibility_rules r
            JOIN public.products p ON p.id = r.ref_id
            WHERE r.enabled AND r.dimension='product' AND r.mode='exclude' AND p.id=p_product_id
        );
    END IF;
    RETURN (
WITH regras AS (
        SELECT r.* FROM public.bot_catalog_visibility_rules r WHERE r.enabled
    ), alvo AS (
        SELECT p.id, p.category_id, p.brand_id, p.quality_level_id, p.manufacturer_id,
               (SELECT array_agg(ps.supplier_id) FROM product_suppliers ps WHERE ps.product_id=p.id) AS suppliers,
               (SELECT array_agg(pcl.category_id) FROM product_category_links pcl WHERE pcl.product_id=p.id) AS category_links
        FROM products p WHERE p.id=p_product_id
    )
    SELECT
      NOT EXISTS (SELECT 1 FROM regras r WHERE r.mode='exclude' AND (
          (r.dimension='product' AND r.ref_id=(SELECT id FROM alvo)) OR
          (r.dimension='supplier' AND r.ref_id = ANY(COALESCE((SELECT suppliers FROM alvo),'{}'::uuid[]))) OR
          (r.dimension='category' AND (r.ref_id=(SELECT category_id FROM alvo) OR r.ref_id = ANY(COALESCE((SELECT category_links FROM alvo),'{}'::uuid[])))) OR
          (r.dimension='brand' AND r.ref_id=(SELECT brand_id FROM alvo)) OR
          (r.dimension='quality' AND r.ref_id=(SELECT quality_level_id FROM alvo)) OR
          (r.dimension='manufacturer' AND r.ref_id=(SELECT manufacturer_id FROM alvo))
      ))
      AND (
        NOT EXISTS (SELECT 1 FROM regras WHERE mode='include')
        OR EXISTS (SELECT 1 FROM regras r WHERE r.mode='include' AND (
          (r.dimension='product' AND r.ref_id=(SELECT id FROM alvo)) OR
          (r.dimension='supplier' AND r.ref_id = ANY(COALESCE((SELECT suppliers FROM alvo),'{}'::uuid[]))) OR
          (r.dimension='category' AND (r.ref_id=(SELECT category_id FROM alvo) OR r.ref_id = ANY(COALESCE((SELECT category_links FROM alvo),'{}'::uuid[])))) OR
          (r.dimension='brand' AND r.ref_id=(SELECT brand_id FROM alvo)) OR
          (r.dimension='quality' AND r.ref_id=(SELECT quality_level_id FROM alvo)) OR
          (r.dimension='manufacturer' AND r.ref_id=(SELECT manufacturer_id FROM alvo))
        ))
      )
    );
END;
$$;


--
-- Name: bump_product_row_version(); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.bump_product_row_version() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    NEW.row_version := OLD.row_version + 1;
    RETURN NEW;
END;
$$;


--
-- Name: compatibility_model_key(text); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.compatibility_model_key(p_model text) RETURNS text
    LANGUAGE sql IMMUTABLE
    AS $$
    SELECT btrim(regexp_replace(regexp_replace(regexp_replace(
        translate(lower(coalesce(p_model, '')), 'áàâãéêíóôõúçª', 'aaaaeeiooouca'),
        '(\s*/?\s*(c|s)\s*/?\s*aro)|(\s+(com|sem)\s+aro)|(\s+borda\s+(fina|grossa))|(\s*b\s*/\s*(fina|grossa))', '', 'gi'),
        '\s*(wefix|china|nacional|original|incel|incell|oled|preto|branco|1a?\s*linha|vezr|mecanic|mechanic|ak|prime|premium|gold)\y', '', 'gi'),
        '\s+', ' ', 'g'), ' /')
$$;


--
-- Name: ensure_brand(text); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.ensure_brand(p_name text) RETURNS bigint
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_norm text;
    v_id bigint;
BEGIN
    v_norm := catalog.norm_text(NULLIF(p_name,''));
    IF v_norm='' THEN RETURN NULL; END IF;
    SELECT id INTO v_id FROM catalog.brands WHERE normalized_name=v_norm;
    IF v_id IS NOT NULL THEN RETURN v_id; END IF;
    INSERT INTO catalog.brands(name,normalized_name) VALUES(trim(p_name),v_norm)
    RETURNING id INTO v_id;
    RETURN v_id;
END;
$$;


--
-- Name: ensure_category(text); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.ensure_category(p_name text) RETURNS bigint
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_norm text;
    v_id bigint;
    v_policy bigint;
BEGIN
    v_norm := catalog.norm_text(NULLIF(p_name,''));
    IF v_norm='' THEN v_norm := 'sem categoria'; END IF;

    SELECT id INTO v_id FROM catalog.categories WHERE normalized_name=v_norm;
    IF v_id IS NOT NULL THEN RETURN v_id; END IF;

    IF v_norm IN ('tela','telas','frontal','frontais','display','displays') THEN
        SELECT id INTO v_policy FROM catalog.warranty_policies WHERE code='SCREEN_STANDARD_3M';
    END IF;

    INSERT INTO catalog.categories(code,name,normalized_name,default_warranty_policy_id)
    VALUES (
        'CAT-' || upper(substr(md5(v_norm),1,8)),
        COALESCE(NULLIF(trim(p_name),''),'Sem categoria'),
        v_norm,
        v_policy
    )
    RETURNING id INTO v_id;
    RETURN v_id;
END;
$$;


--
-- Name: ensure_device_model(bigint, text); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.ensure_device_model(p_brand_id bigint, p_name text) RETURNS bigint
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_norm text;
    v_id bigint;
BEGIN
    v_norm := catalog.norm_text(NULLIF(p_name,''));
    IF v_norm='' THEN RETURN NULL; END IF;
    SELECT id INTO v_id
      FROM catalog.device_models
     WHERE COALESCE(brand_id,0)=COALESCE(p_brand_id,0)
       AND normalized_name=v_norm;
    IF v_id IS NOT NULL THEN RETURN v_id; END IF;
    INSERT INTO catalog.device_models(brand_id,name,normalized_name)
    VALUES(p_brand_id,trim(p_name),v_norm)
    RETURNING id INTO v_id;
    RETURN v_id;
END;
$$;


--
-- Name: mirror_legacy_product(bigint); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.mirror_legacy_product(p_legacy_id bigint) RETURNS bigint
    LANGUAGE plpgsql
    AS $$
DECLARE
    r public.produtos%ROWTYPE;
    v_source_key text;
    v_source_type text;
    v_product_id bigint;
    v_category_id bigint;
    v_brand_id bigint;
    v_model_id bigint;
    v_warranty_id bigint;
    v_sync_actor text;
BEGIN
    SELECT * INTO r FROM public.produtos WHERE id = p_legacy_id;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;

    v_source_key := COALESCE(NULLIF(r.chave_fonte, ''), 'public.produtos:' || r.id::text);
    v_source_type := CASE lower(btrim(r.fonte))
        WHEN 'google_sheets' THEN 'GOOGLE_SHEETS_TELAS'
        WHEN 'google_sheets_baterias' THEN 'GOOGLE_SHEETS_BATERIAS'
        ELSE NULL
    END;
    IF v_source_type IS NULL THEN
        RAISE EXCEPTION 'Unmapped product source: %', r.fonte;
    END IF;
    v_sync_actor := CASE v_source_type
        WHEN 'GOOGLE_SHEETS_TELAS' THEN 'SYNC_TELAS'
        WHEN 'GOOGLE_SHEETS_BATERIAS' THEN 'SYNC_BATERIAS'
    END;

    v_category_id := catalog.ensure_category(r.categoria);
    v_brand_id := catalog.ensure_brand(r.marca);
    v_model_id := catalog.ensure_device_model(v_brand_id, r.modelo);

    IF catalog.norm_text(r.descricao) LIKE '%wefix%' THEN
        SELECT id INTO v_warranty_id
          FROM catalog.warranty_policies
         WHERE code = 'SCREEN_WEFIX_6M';
    ELSE
        SELECT default_warranty_policy_id INTO v_warranty_id
          FROM catalog.categories
         WHERE id = v_category_id;
    END IF;

    SELECT ps.product_id INTO v_product_id
      FROM catalog.product_sources ps
     WHERE ps.source_type = v_source_type
       AND ps.source_key = v_source_key;

    IF v_product_id IS NULL THEN
        INSERT INTO catalog.products(
            code, name, description, category_id, brand_id, device_model_id,
            price, availability, active, source_managed, warranty_policy_id,
            created_by, updated_by
        ) VALUES (
            catalog.next_product_code(), r.descricao, r.descricao,
            v_category_id, v_brand_id, v_model_id, r.preco,
            r.disponibilidade, r.ativo, true, v_warranty_id,
            v_sync_actor, v_sync_actor
        ) RETURNING id INTO v_product_id;
    ELSE
        UPDATE catalog.products
           SET name = r.descricao,
               description = r.descricao,
               category_id = v_category_id,
               brand_id = v_brand_id,
               device_model_id = v_model_id,
               price = r.preco,
               availability = r.disponibilidade,
               active = r.ativo,
               source_managed = true,
               warranty_policy_id = COALESCE(v_warranty_id, warranty_policy_id),
               updated_by = v_sync_actor,
               updated_at = now()
         WHERE id = v_product_id;
    END IF;

    INSERT INTO catalog.product_sources(
        product_id, source_type, source_key, source_record_id,
        source_payload, source_hash, last_synced_at
    ) VALUES (
        v_product_id, v_source_type, v_source_key, r.id::text,
        to_jsonb(r), md5(to_jsonb(r)::text), now()
    )
    ON CONFLICT (source_type, source_key) DO UPDATE SET
        product_id = EXCLUDED.product_id,
        source_record_id = EXCLUDED.source_record_id,
        source_payload = EXCLUDED.source_payload,
        source_hash = EXCLUDED.source_hash,
        last_synced_at = now();

    INSERT INTO catalog.inventory_balance(product_id, on_hand, reserved)
    VALUES (v_product_id, 0, 0)
    ON CONFLICT (product_id) DO NOTHING;

    RETURN v_product_id;
END;
$$;


--
-- Name: next_product_code(); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.next_product_code() RETURNS text
    LANGUAGE sql
    AS $$
    SELECT 'AP-' || lpad(nextval('catalog.product_code_seq')::text, 6, '0');
$$;


--
-- Name: norm_text(text); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.norm_text(p_value text) RETURNS text
    LANGUAGE sql IMMUTABLE
    AS $$
    SELECT lower(regexp_replace(trim(COALESCE(p_value,'')), '\\s+', ' ', 'g'));
$$;


--
-- Name: product_compatibilidades_expandidas(uuid); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.product_compatibilidades_expandidas(p_product_id uuid) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'catalog'
    AS $$
    WITH frame AS (
        SELECT CASE
            WHEN coalesce(p.frame_type,'') = 'com_aro' OR coalesce(p.metadata->>'frame_edge','') = 'com_aro'
                 OR coalesce(p.name,'') ~* '(c\s*/?\s*aro|com\s+aro)'
                 OR coalesce(p.description,'') ~* '(c\s*/?\s*aro|com\s+aro)' THEN 'C/ARO'
            WHEN coalesce(p.frame_type,'') = 'sem_aro' OR coalesce(p.metadata->>'frame_edge','') = 'sem_aro'
                 OR coalesce(p.name,'') ~* '(s\s*/?\s*aro|sem\s+aro)'
                 OR coalesce(p.description,'') ~* '(s\s*/?\s*aro|sem\s+aro)' THEN 'S/ARO'
            ELSE NULL END AS ft
        FROM public.products p WHERE p.id = p_product_id
    ), bases AS (
        SELECT catalog.compatibility_model_key(dm.name) AS model_key
        FROM public.product_device_models pdm
        JOIN public.device_models dm ON dm.id = pdm.device_model_id
        WHERE pdm.product_id = p_product_id
    ), expanded AS (
        SELECT DISTINCT g.model_name
        FROM catalog.device_compatibility_group g
        JOIN bases b ON b.model_key = g.model_key
        CROSS JOIN frame f
        WHERE f.ft IS NOT NULL AND g.frame_type = f.ft
    )
    SELECT CASE WHEN EXISTS (SELECT 1 FROM expanded)
        THEN (SELECT string_agg(model_name, ' / ' ORDER BY model_name) FROM expanded)
        ELSE '' END;
$$;


--
-- Name: product_manufacturer_code_from_catalog(uuid); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.product_manufacturer_code_from_catalog(p_product_id uuid) RETURNS text
    LANGUAGE sql STABLE
    AS $$
    WITH inv AS (
        SELECT public_device_model_id,
               lower(btrim(normalized_public_model_name)) AS nome,
               btrim(split_part(technical_model_codes, ';', 1)) AS code,
               lower(btrim(public_brand_name)) AS marca
        FROM catalog.model_normalization_inventory
        WHERE btrim(split_part(technical_model_codes, ';', 1)) <> ''
          AND lower(btrim(split_part(technical_model_codes, ';', 1)))
              NOT IN ('não localizado', 'n/a', 'na', '-', 'unknown')
    ),
    produto AS (
        SELECT catalog.compatibility_model_key(p.name) AS chave,
               CASE
                   WHEN lower(btrim(br.name)) = 'apple' THEN 'iphone'
                   WHEN lower(btrim(br.name)) = 'tablet samsung' THEN 'samsung'
                   ELSE lower(btrim(br.name))
               END AS marca
        FROM public.products p
        LEFT JOIN public.brands br ON br.id = p.brand_id
        WHERE p.id = p_product_id
    ),
    tokens AS (
        SELECT regexp_split_to_array(chave, '\s+') AS arr FROM produto
    ),
    ngrams AS (
        SELECT g.gram,
               cardinality(string_to_array(g.gram, ' ')) AS n
        FROM tokens t
        CROSS JOIN LATERAL generate_series(
            1,
            least(4, coalesce(array_length(t.arr, 1), 0))
        ) AS s(n)
        CROSS JOIN LATERAL (
            SELECT array_to_string(
                t.arr[s.n:least(s.n + 3, array_length(t.arr, 1))],
                ' '
            ) AS gram
        ) g
        WHERE btrim(g.gram) <> ''
    ),
    por_id AS (
        SELECT i.code
        FROM public.product_device_models pdm
        JOIN inv i ON i.public_device_model_id = pdm.device_model_id
        CROSS JOIN produto pr
        WHERE pdm.product_id = p_product_id
          AND (i.marca = pr.marca OR coalesce(i.marca, '') = '')
        ORDER BY i.code
        LIMIT 1
    ),
    por_nome AS (
        SELECT i.code
        FROM public.product_device_models pdm
        JOIN public.device_models dm ON dm.id = pdm.device_model_id
        JOIN inv i ON i.nome = lower(btrim(dm.name))
        CROSS JOIN produto pr
        WHERE pdm.product_id = p_product_id
          AND (i.marca = pr.marca OR coalesce(i.marca, '') = '')
        ORDER BY i.code
        LIMIT 1
    ),
    por_ngram AS (
        SELECT l.code
        FROM ngrams g
        JOIN catalog.manufacturer_code_lookup l
          ON l.model_key = lower(btrim(g.gram))
        JOIN inv i ON i.code = l.code
        CROSS JOIN produto pr
        WHERE i.marca = pr.marca
        ORDER BY g.n DESC, length(g.gram) DESC, l.code
        LIMIT 1
    )
    SELECT COALESCE(
        (SELECT code FROM por_id),
        (SELECT code FROM por_nome),
        (SELECT code FROM por_ngram)
    );
$$;


--
-- Name: produto_unificado_dados(uuid); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.produto_unificado_dados(p_product_id uuid) RETURNS catalog.tp_produto_unificado
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'catalog'
    AS $_$
DECLARE
    v_nome text;
    v_cat text;
    v_marca text;
    v_aro text;
    v_cat_label text;
    v_marca_sig text;
    v_label text;
    v_sig text;
    v_raw text[] := '{}';
    v_exib text[] := '{}';
    v_sigs text[] := '{}';
BEGIN
    SELECT p.name,
           COALESCE(NULLIF(c.name, ''), ''),
           COALESCE(b.name, '')
      INTO v_nome, v_cat, v_marca
      FROM products p
      LEFT JOIN product_categories c
        ON c.id = COALESCE(
               (SELECT pcl.category_id FROM product_category_links pcl
                 WHERE pcl.product_id = p.id ORDER BY pcl.category_id LIMIT 1),
               p.category_id)
      LEFT JOIN brands b ON b.id = p.brand_id
     WHERE p.id = p_product_id;

    IF v_nome IS NULL THEN
        RETURN NULL;
    END IF;

    v_cat_label := CASE
        WHEN v_cat ~* 'tela|frontal|display' THEN 'FRONTAL'
        WHEN v_cat ~* 'bateria' THEN 'BATERIA'
        ELSE upper(btrim(regexp_replace(v_cat, '\s+', ' ', 'g')))
    END;
    IF v_cat_label = '' THEN
        v_cat_label := 'PRODUTO';
    END IF;

    v_marca_sig := upper(regexp_replace(COALESCE(v_marca, ''), '[^A-Za-z0-9]', '', 'g'));

    -- O aro também aparece colado ao fornecedor no cadastro: WEFIXS/ARO,
    -- CHINAS/ARO, WEFIXC/ARO. Essas formas precisam cair no mesmo grupo.
    IF COALESCE(v_nome, '') ~* '(^|[^a-z0-9])(s\s*/?\s*a\s*/?\s*ro|sem\s+aro)([^a-z0-9]|$)' OR
       COALESCE(v_nome, '') ~* '(wefix|china|incel|oled|uuf|macaquinho)s\s*/?\s*aro' THEN
        v_aro := 'SEM ARO';
    ELSIF COALESCE(v_nome, '') ~* '(^|[^a-z0-9])(c\s*/?\s*aro|com\s+aro)([^a-z0-9]|$)' OR
          COALESCE(v_nome, '') ~* '(wefix|china|incel|oled|uuf|macaquinho)c\s*/?\s*aro' THEN
        v_aro := 'C/ARO';
    ELSE
        v_aro := '';
    END IF;

    -- Nenhuma lista externa, heurística de nome ou fonte "do sistema".
    -- As duas fontes abaixo são tabelas/funções do próprio banco.
    FOR v_label, v_sig IN
        WITH fontes AS (
            SELECT dm.name AS nome_modelo, 1 AS prioridade
              FROM product_device_models pdm
              JOIN device_models dm ON dm.id = pdm.device_model_id
             WHERE pdm.product_id = p_product_id
            UNION ALL
            SELECT trim(x) AS nome_modelo, 2 AS prioridade
              FROM regexp_split_to_table(
                     COALESCE(catalog.product_compatibilidades_expandidas(p_product_id), ''),
                     '\s*/\s*') AS x
             WHERE trim(x) <> ''
        ), limpo AS (
            SELECT upper(btrim(regexp_replace(
                regexp_replace(
                    regexp_replace(
                        regexp_replace(nome_modelo, '^(MOTOROLA|MOTO|SAMSUNG|GALAXY)\s+', '', 'i'),
                        '(?i)(\s*/?\s*(c|s)\s*/?\s*aro)|(\s+(com|sem)\s+aro)|(\s+borda\s+(fina|grossa))', '', 'g'),
                    '(?i)\s*(wefix|china|nacional|original|incel|incell|oled|preto|branco|1a?\s*linha|vezr|mecanic|mechanic|ak|prime|premium|gold)', '', 'g'),
                '\s+', ' ', 'g'), ' /-')) AS label,
                   prioridade
              FROM fontes
        ), assinaturas AS (
            SELECT label,
                   upper(regexp_replace(label, '[^A-Za-z0-9]', '', 'g')) AS sig,
                   prioridade
              FROM limpo
             WHERE label <> ''
               -- Família validada: apenas G34, G13, G23, G45 5G e G53 5G.
               AND NOT (
                   v_cat_label = 'FRONTAL'
                   AND v_marca_sig = 'MOTOROLA'
                   AND v_nome ~* '(g13|g23|g34|g45|g53)'
                   AND upper(regexp_replace(label, '[^A-Za-z0-9]', '', 'g'))
                       IN ('G45','G53','G345G')
               )
        ), dedup AS (
            SELECT DISTINCT ON (sig) label, sig, prioridade
              FROM assinaturas
             WHERE sig <> ''
             ORDER BY sig, prioridade
        )
        SELECT label, sig
          FROM dedup
         ORDER BY CASE sig
                    WHEN 'G34' THEN 0
                    WHEN 'G13' THEN 1
                    WHEN 'G23' THEN 2
                    WHEN 'G455G' THEN 3
                    WHEN 'G535G' THEN 4
                    ELSE 9
                  END,
                  label
    LOOP
        v_sigs := v_sigs || v_sig;
        v_raw := v_raw || v_label;
        v_exib := v_exib || CASE WHEN v_marca_sig = 'MOTOROLA'
                                 THEN 'MOTO ' || v_label
                                 ELSE v_label END;
    END LOOP;

    RETURN ROW(
        v_cat_label || '|' || v_marca_sig || '|' ||
            COALESCE(array_to_string(v_sigs, '|'), '') || '|' || v_aro,
        trim(v_cat_label || ' ' ||
             COALESCE(array_to_string(v_exib, ' / '), upper(v_nome)) ||
             ' ' || v_aro),
        COALESCE(array_to_string(v_exib, ' / '), ''),
        v_aro,
        v_cat_label
    )::catalog.tp_produto_unificado;
END;
$_$;


--
-- Name: refresh_bot_compat_resolvida(uuid); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.refresh_bot_compat_resolvida(p_product_id uuid DEFAULT NULL::uuid) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'catalog'
    AS $$
BEGIN
    DELETE FROM catalog.bot_compat_resolvida
    WHERE p_product_id IS NULL OR product_id = p_product_id;

    INSERT INTO catalog.bot_compat_resolvida(product_id, compatibilidades)
    WITH produtos AS (
        SELECT p.id,
               CASE
                   WHEN coalesce(p.frame_type, '') = 'com_aro'
                     OR coalesce(p.metadata->>'frame_edge', '') = 'com_aro'
                     OR coalesce(p.name, '') ~* '(c\s*/?\s*aro|com\s+aro)'
                     OR coalesce(p.description, '') ~* '(c\s*/?\s*aro|com\s+aro)' THEN 'C/ARO'
                   WHEN coalesce(p.frame_type, '') = 'sem_aro'
                     OR coalesce(p.metadata->>'frame_edge', '') = 'sem_aro'
                     OR coalesce(p.name, '') ~* '(s\s*/?\s*aro|sem\s+aro)'
                     OR coalesce(p.description, '') ~* '(s\s*/?\s*aro|sem\s+aro)' THEN 'S/ARO'
                   ELSE NULL
               END AS frame_type
        FROM public.products p
        WHERE p_product_id IS NULL OR p.id = p_product_id
    ), bases AS (
        SELECT pdm.product_id,
               catalog.compatibility_model_key(dm.name) AS model_key
        FROM public.product_device_models pdm
        JOIN public.device_models dm ON dm.id = pdm.device_model_id
        WHERE p_product_id IS NULL OR pdm.product_id = p_product_id
    ), expandidos AS (
        SELECT b.product_id,
               string_agg(DISTINCT g.model_name, ' / ' ORDER BY g.model_name) AS compatibilidades
        FROM bases b
        JOIN produtos pr ON pr.id = b.product_id AND pr.frame_type IS NOT NULL
        JOIN catalog.device_compatibility_group g
          ON g.model_key = b.model_key AND g.frame_type = pr.frame_type
        GROUP BY b.product_id
    )
    SELECT product_id, compatibilidades
    FROM expandidos
    WHERE btrim(compatibilidades) <> '';
END;
$$;


--
-- Name: refresh_from_legacy(); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.refresh_from_legacy() RETURNS integer
    LANGUAGE plpgsql
    AS $$
DECLARE
    r record;
    v_count integer := 0;
BEGIN
    FOR r IN SELECT id FROM public.produtos ORDER BY id LOOP
        PERFORM catalog.mirror_legacy_product(r.id);
        v_count := v_count + 1;
    END LOOP;
    RETURN v_count;
END;
$$;


--
-- Name: tg_refresh_bot_compat_by_model(); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.tg_refresh_bot_compat_by_model() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'catalog'
    AS $$
DECLARE
    v_model_id uuid;
    r record;
BEGIN
    IF TG_OP = 'DELETE' THEN
        v_model_id := OLD.id;
    ELSE
        v_model_id := NEW.id;
    END IF;
    FOR r IN
        SELECT DISTINCT product_id
        FROM public.product_device_models
        WHERE device_model_id = v_model_id
    LOOP
        PERFORM catalog.refresh_bot_compat_resolvida(r.product_id);
    END LOOP;
    RETURN NULL;
END;
$$;


--
-- Name: tg_refresh_bot_compat_resolvida(); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.tg_refresh_bot_compat_resolvida() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'catalog'
    AS $$
DECLARE
    v_product_id uuid;
    v jsonb;
BEGIN
    v := CASE WHEN TG_OP = 'DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
    IF v ? 'product_id' THEN
        v_product_id := (v ->> 'product_id')::uuid;
    ELSIF v ? 'id' THEN
        v_product_id := (v ->> 'id')::uuid;
    END IF;
    IF v_product_id IS NOT NULL THEN
        PERFORM catalog.refresh_bot_compat_resolvida(v_product_id);
    END IF;
    RETURN NULL;
END;
$$;


--
-- Name: tg_refresh_product_manufacturer_code(); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.tg_refresh_product_manufacturer_code() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        UPDATE public.products
        SET manufacturer_code = catalog.product_manufacturer_code_from_catalog(OLD.product_id)
        WHERE id = OLD.product_id;
        RETURN OLD;
    END IF;
    UPDATE public.products
    SET manufacturer_code = catalog.product_manufacturer_code_from_catalog(NEW.product_id)
    WHERE id = NEW.product_id;
    RETURN NEW;
END;
$$;


--
-- Name: trg_legacy_product_delete(); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.trg_legacy_product_delete() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_source_key text;
    v_source_type text;
BEGIN
    v_source_key := COALESCE(NULLIF(OLD.chave_fonte, ''), 'public.produtos:' || OLD.id::text);
    v_source_type := CASE lower(btrim(OLD.fonte))
        WHEN 'google_sheets' THEN 'GOOGLE_SHEETS_TELAS'
        WHEN 'google_sheets_baterias' THEN 'GOOGLE_SHEETS_BATERIAS'
        ELSE NULL
    END;
    IF v_source_type IS NULL THEN
        RAISE EXCEPTION 'Unmapped product source on delete: %', OLD.fonte;
    END IF;

    UPDATE catalog.products p
       SET active = false,
           updated_by = CASE v_source_type
               WHEN 'GOOGLE_SHEETS_TELAS' THEN 'SYNC_TELAS_DELETE'
               WHEN 'GOOGLE_SHEETS_BATERIAS' THEN 'SYNC_BATERIAS_DELETE'
           END,
           updated_at = now()
      FROM catalog.product_sources s
     WHERE s.product_id = p.id
       AND s.source_type = v_source_type
       AND s.source_key = v_source_key;
    RETURN OLD;
END;
$$;


--
-- Name: trg_mirror_legacy_product(); Type: FUNCTION; Schema: catalog; Owner: -
--

CREATE FUNCTION catalog.trg_mirror_legacy_product() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    PERFORM catalog.mirror_legacy_product(NEW.id);
    RETURN NEW;
END;
$$;


--
-- Name: ap_capture(); Type: FUNCTION; Schema: ops; Owner: -
--

CREATE FUNCTION ops.ap_capture() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog'
    AS $$
DECLARE a jsonb:=to_jsonb(OLD); b jsonb:=to_jsonb(NEW); r jsonb:=coalesce(b,a);
BEGIN
 IF TG_TABLE_NAME='help_pendings' AND TG_OP='UPDATE' AND
 (a->>'status',a->>'human_mode') IS NOT DISTINCT FROM (b->>'status',b->>'human_mode') THEN RETURN NULL; END IF;
 INSERT INTO ops.ap_history(origin,operation,channel,peer,previous,current_mode,pending)
 VALUES(TG_TABLE_NAME,TG_OP,r->>'session',r->>'chat_id',
 coalesce(a->>'mode',a->>'paused_at',(a->>'status')||':'||(a->>'human_mode')),
 coalesce(b->>'mode',b->>'paused_at',(b->>'status')||':'||(b->>'human_mode')),
 CASE WHEN TG_TABLE_NAME='help_pendings' THEN (r->>'id')::bigint END);
 RETURN NULL;
EXCEPTION WHEN OTHERS THEN RAISE WARNING 'ap_capture %',SQLSTATE; RETURN NULL;
END $$;


--
-- Name: atual_notify_catalog_changed(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.atual_notify_catalog_changed() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    PERFORM pg_notify(
        'atual_catalog_changed',
        TG_TABLE_SCHEMA || '.' || TG_TABLE_NAME || ':' || TG_OP
    );
    RETURN NULL;
END;
$$;


--
-- Name: bot_keyword_rules_touch(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.bot_keyword_rules_touch() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END $$;


--
-- Name: fn_bot_fallback_audit(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fn_bot_fallback_audit() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    v_session text;
    v_telefone text;
    v_gatilho text;
BEGIN
    IF NEW.message_kind IS DISTINCT FROM 'FALLBACK_HUMAN' THEN
        RETURN NEW;
    END IF;
    SELECT a.session, a.phone_e164 INTO v_session, v_telefone
    FROM ops.attendances a WHERE a.id = NEW.attendance_id;
    SELECT m.message_text INTO v_gatilho
    FROM ops.attendance_messages m
    WHERE m.attendance_id = NEW.attendance_id
      AND m.direction = 'IN'
      AND m.occurred_at <= NEW.occurred_at
    ORDER BY m.occurred_at DESC LIMIT 1;
    INSERT INTO public.bot_fallback_audit
        (session, telefone, gatilho, mensagem, occurred_at)
    VALUES (v_session, v_telefone, v_gatilho, NEW.message_text, NEW.occurred_at);
    RETURN NEW;
END;
$$;


--
-- Name: guard_product_barcode_collision(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.guard_product_barcode_collision() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
  v_normalized TEXT;
  v_conflict UUID;
BEGIN
  IF NULLIF(btrim(NEW.barcode),'') IS NULL THEN RETURN NEW; END IF;
  v_normalized := lower(btrim(NEW.barcode));
  PERFORM pg_advisory_xact_lock(hashtextextended('atual-pecas-code:' || v_normalized, 0));
  SELECT i.product_id INTO v_conflict FROM product_identifiers i
    WHERE i.product_id <> NEW.id
      AND ((i.identifier_type='barcode' AND i.normalized_value=v_normalized)
        OR (i.identifier_type='qr_code' AND i.code_value=btrim(NEW.barcode)))
    LIMIT 1;
  IF v_conflict IS NOT NULL THEN
    RAISE unique_violation USING CONSTRAINT='product_identifiers_cross_catalog_unique',
      MESSAGE='Código já vinculado a outro produto';
  END IF;
  RETURN NEW;
END;
$$;


--
-- Name: guard_product_identifier_collision(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.guard_product_identifier_collision() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
  v_conflict UUID;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('atual-pecas-code:' || NEW.normalized_value, 0));
  IF NEW.identifier_type = 'barcode' THEN
    SELECT p.id INTO v_conflict FROM products p
      WHERE p.id <> NEW.product_id AND NULLIF(btrim(p.barcode),'') IS NOT NULL
        AND lower(btrim(p.barcode)) = NEW.normalized_value
      LIMIT 1;
  ELSE
    SELECT p.id INTO v_conflict FROM products p
      WHERE p.id <> NEW.product_id AND btrim(COALESCE(p.barcode,'')) = NEW.code_value
      LIMIT 1;
  END IF;
  IF v_conflict IS NOT NULL THEN
    RAISE unique_violation USING CONSTRAINT='product_identifiers_cross_catalog_unique',
      MESSAGE='Código já vinculado a outro produto';
  END IF;
  RETURN NEW;
END;
$$;


--
-- Name: next_customer_order_number_5digits(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.next_customer_order_number_5digits() RETURNS bigint
    LANGUAGE plpgsql
    AS $$
DECLARE
  candidate bigint;
  start_number bigint;
  attempt integer;
BEGIN
  -- Tenta aleatoriamente primeiro; o ledger resolve corrida entre transações.
  FOR attempt IN 1..200 LOOP
    candidate := 10000 + floor(random() * 90000)::bigint;
    INSERT INTO public.customer_order_number_ledger(order_number)
    VALUES (candidate)
    ON CONFLICT (order_number) DO NOTHING;
    IF FOUND THEN
      RETURN candidate;
    END IF;
  END LOOP;

  -- Varredura completa a partir de um ponto aleatório, apenas se quase esgotado.
  start_number := 10000 + floor(random() * 90000)::bigint;
  FOR attempt IN 0..89999 LOOP
    candidate := 10000 + (((start_number - 10000) + attempt) % 90000);
    INSERT INTO public.customer_order_number_ledger(order_number)
    VALUES (candidate)
    ON CONFLICT (order_number) DO NOTHING;
    IF FOUND THEN
      RETURN candidate;
    END IF;
  END LOOP;

  RAISE EXCEPTION 'Sem números de pedido de 5 dígitos disponíveis';
END;
$$;


--
-- Name: products_search_tags_auto(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.products_search_tags_auto() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
  cat text;
  tags text[] := ARRAY[]::text[];
  sinonimos text[];
  token text;
BEGIN
  SELECT name INTO cat FROM public.product_categories WHERE id=NEW.category_id;
  sinonimos := CASE
    WHEN cat ILIKE '%tela%' OR cat ILIKE '%frontal%' THEN ARRAY['tela','frontal','display']
    WHEN cat ILIKE '%bateria%' THEN ARRAY['bateria','bateria de celular']
    WHEN cat ILIKE '%dock%' THEN ARRAY['plaquinha','placa de carga','subplaca','dock','dock de carga','conector de carga']
    WHEN cat ILIKE '%c[âa]mera%' THEN ARRAY['câmera','camera']
    WHEN cat ILIKE '%lente%' THEN ARRAY['lente','lente de câmera']
    WHEN cat ILIKE '%falante%' THEN ARRAY['falante','alto falante']
    WHEN cat ILIKE '%tampa%' THEN ARRAY['tampa','tampa traseira']
    WHEN cat ILIKE '%pel%' THEN ARRAY['película','pelicula']
    WHEN cat ILIKE '%capa%' THEN ARRAY['capa','capa de celular']
    ELSE ARRAY[]::text[]
  END;
  tags := tags || sinonimos;
  FOR token IN
    SELECT DISTINCT lower(regexp_replace(x, '[^a-z0-9]', '', 'g'))
    FROM regexp_split_to_table(coalesce(NEW.name, ''), '\s+') AS x
    WHERE length(x) >= 3
  LOOP
    IF token <> '' AND NOT (token = ANY(tags)) THEN tags := tags || token; END IF;
  END LOOP;
  IF array_length(tags, 1) > 30 THEN tags := tags[1:30]; END IF;
  IF coalesce(jsonb_array_length(NEW.metadata -> 'search_tags'), 0) = 0 THEN
    NEW.metadata := jsonb_set(coalesce(NEW.metadata, '{}'::jsonb), '{search_tags}', to_jsonb(tags));
  END IF;
  RETURN NEW;
END $$;


--
-- Name: suppliers_sync_contato(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.suppliers_sync_contato() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    NEW.contact_name := NEW.contato;
  ELSIF NEW.contato IS DISTINCT FROM OLD.contato THEN
    NEW.contact_name := NEW.contato;
  ELSIF NEW.contact_name IS DISTINCT FROM OLD.contact_name THEN
    NEW.contato := NEW.contact_name;
  END IF;
  RETURN NEW;
END $$;


--
-- Name: wa4_capture(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.wa4_capture() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog'
    AS $_$
BEGIN
 IF TG_OP='INSERT' THEN
  NEW.wa4_intake := coalesce(NEW.order_id IS NULL AND NEW.sender ~ '^[1-9][0-9]{9,14}$'
   AND length(NEW.message_id)<240 AND NEW.message_id ~ '[^[:space:]]'
   AND NEW.message_occurred_at IS NOT NULL AND NEW.message_text ~ '[^[:space:]]',false);
 ELSIF NEW.wa4_intake IS DISTINCT FROM OLD.wa4_intake OR (OLD.wa4_intake AND
  (ROW(NEW.sender,NEW.message_id,NEW.message_occurred_at) IS DISTINCT FROM ROW(OLD.sender,OLD.message_id,OLD.message_occurred_at)
   OR (NEW.message_text IS NOT NULL AND NEW.message_text IS DISTINCT FROM OLD.message_text)
   OR (OLD.order_id IS NOT NULL AND NEW.order_id IS DISTINCT FROM OLD.order_id))) THEN
  RAISE EXCEPTION 'WA4 immutable identity';
 END IF;
 RETURN NEW;
END $_$;


--
-- Name: wa4_guard_payment(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.wa4_guard_payment() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog'
    AS $_$
BEGIN
 IF TG_OP='UPDATE' AND (OLD.wa4_queue_id IS NOT NULL OR NEW.wa4_queue_id IS NOT NULL) THEN
  IF ROW(OLD.wa4_queue_id,OLD.order_id,OLD.payment_method,OLD.total_paid) IS DISTINCT FROM
     ROW(NEW.wa4_queue_id,NEW.order_id,NEW.payment_method,NEW.total_paid) THEN
   IF NOT (
     OLD.wa4_queue_id=NEW.wa4_queue_id
     AND OLD.order_id=NEW.order_id
     AND OLD.total_paid=NEW.total_paid
     AND OLD.payment_method='nao_informado'
     AND NEW.payment_method IN ('pix','dinheiro')
     AND EXISTS (
       SELECT 1 FROM public.customer_orders o
       WHERE o.id=NEW.order_id
         AND o.metadata->>'wa4_payment_pending'='false'
         AND o.metadata->>'wa4_payment_question_answered'='true'
         AND o.metadata->>'wa4_payment_choice'=NEW.payment_method
     )
   ) THEN
    RAISE EXCEPTION 'immutable WA4 payment';
   END IF;
  END IF;
 END IF;
 IF TG_OP='INSERT' AND NEW.wa4_queue_id IS NOT NULL THEN
  PERFORM 1 FROM public.print_agent_queue q WHERE q.id=NEW.wa4_queue_id AND q.order_id=NEW.order_id
   AND q.wa4_intake IS TRUE AND q.wa4_review IS NULL AND q.message_text IS NOT NULL
   AND (NEW.payment_method<>'nao_informado' OR (q.wa4_key_hash IS NOT NULL AND (
     EXISTS (
       SELECT 1 FROM public.wa4_sender_start b
       JOIN public.print_agent_receiver_sync_state c USING(sender)
       JOIN public.app_settings cfg ON cfg.chave='print_agent_settings'
       JOIN public.app_settings rx ON rx.chave='print_agent_receiver'
       WHERE b.sender=q.sender AND rx.valor=b.receiver
        AND (cfg.valor::jsonb->'senders') ? q.sender
        AND b.cursor_revision=c.xmin::text AND b.cursor_updated_at=c.updated_at
        AND b.watermark=c.last_timestamp AND c.scan_offset=0 AND c.scan_until IS NULL AND c.scan_since IS NULL
        AND q.message_occurred_at>to_timestamp(greatest(b.start_epoch,b.watermark))
        AND q.message_occurred_at<=clock_timestamp()
        AND q.wa4_key_hash=sha256(convert_to(substring(q.message_id from '_([A-Za-z0-9]{12,160})$'),'UTF8'))
     )
     OR (
       EXISTS (SELECT 1 FROM public.app_settings cfg WHERE cfg.chave='print_agent_settings'
               AND (cfg.valor::jsonb->'senders') ? q.sender)
       AND q.message_occurred_at IS NOT NULL AND q.message_occurred_at <= clock_timestamp()
       AND q.wa4_key_hash=sha256(convert_to(substring(q.message_id from '_([A-Za-z0-9]{12,160})$'),'UTF8'))
     )
   ))) FOR SHARE;
  IF NOT FOUND THEN RAISE EXCEPTION 'missing WA4 sender continuity'; END IF;
 END IF;
 RETURN NEW;
END $_$;


--
-- Name: wa4_keep_key(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.wa4_keep_key() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog'
    AS $$
BEGIN
 IF OLD.wa4_key_hash IS NOT NULL AND (TG_OP='DELETE' OR NEW.wa4_key_hash IS DISTINCT FROM OLD.wa4_key_hash) THEN
  RAISE EXCEPTION 'Preserve WA4 stable key';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: battery_model_code_alias_update_audit; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.battery_model_code_alias_update_audit (
    dataset_version text NOT NULL,
    mapping_id bigint NOT NULL,
    before_state jsonb NOT NULL,
    applied_state jsonb NOT NULL,
    applied_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: battery_model_code_compatibility; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.battery_model_code_compatibility (
    mapping_id bigint NOT NULL,
    battery_code_printed text NOT NULL,
    battery_code_normalized text NOT NULL,
    manufacturer text NOT NULL,
    commercial_model text NOT NULL,
    model_key text NOT NULL,
    technical_model_codes jsonb DEFAULT '[]'::jsonb NOT NULL,
    technical_codes_key text DEFAULT ''::text NOT NULL,
    network_generation text,
    validation_status text NOT NULL,
    evidence_urls jsonb DEFAULT '[]'::jsonb NOT NULL,
    source_list text DEFAULT ''::text NOT NULL,
    dataset_version text NOT NULL,
    imported_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT battery_model_code_compatibility_battery_code_normalized_check CHECK ((battery_code_normalized ~ '^[A-Z0-9]+$'::text)),
    CONSTRAINT battery_model_code_compatibility_evidence_urls_check CHECK ((jsonb_typeof(evidence_urls) = 'array'::text)),
    CONSTRAINT battery_model_code_compatibility_technical_model_codes_check CHECK ((jsonb_typeof(technical_model_codes) = 'array'::text)),
    CONSTRAINT battery_model_code_compatibility_validation_status_check CHECK ((validation_status = ANY (ARRAY['REGISTRADO_NA_LISTA_LOCAL'::text, 'CODIGO_LOCAL_CORROBORADO_EM_FONTE_WEB'::text, 'CODIGO_CORROBORADO_EM_FONTE_WEB'::text, 'CODIGO_CONFIRMADO_FONTE_FABRICANTE'::text])))
);


--
-- Name: battery_model_code_compatibility_mapping_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

ALTER TABLE catalog.battery_model_code_compatibility ALTER COLUMN mapping_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME catalog.battery_model_code_compatibility_mapping_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: battery_model_code_product_assignment_audit; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.battery_model_code_product_assignment_audit (
    product_id uuid NOT NULL,
    dataset_version text NOT NULL,
    metadata_before jsonb DEFAULT '{}'::jsonb NOT NULL,
    metadata_applied jsonb NOT NULL,
    applied_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: bot_compat_resolvida; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.bot_compat_resolvida (
    product_id uuid NOT NULL,
    compatibilidades text NOT NULL,
    atualizado_em timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: brands; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.brands (
    id bigint NOT NULL,
    name text NOT NULL,
    normalized_name text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: brands_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.brands_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: brands_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.brands_id_seq OWNED BY catalog.brands.id;


--
-- Name: catalog_product_mirror_reconciliations; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.catalog_product_mirror_reconciliations (
    revision text NOT NULL,
    source_sha256 text NOT NULL,
    status text NOT NULL,
    applied_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    applied_by name DEFAULT CURRENT_USER NOT NULL,
    targets jsonb NOT NULL,
    before_products jsonb NOT NULL,
    after_products jsonb NOT NULL,
    reverted_at timestamp with time zone,
    CONSTRAINT catalog_product_mirror_reconciliations_status_check CHECK ((status = ANY (ARRAY['APPLIED'::text, 'REVERTED'::text])))
);


--
-- Name: categories; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.categories (
    id bigint NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    normalized_name text NOT NULL,
    parent_id bigint,
    description text,
    default_warranty_policy_id bigint,
    active boolean DEFAULT true NOT NULL,
    sort_order integer DEFAULT 100 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: categories_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.categories_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: categories_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.categories_id_seq OWNED BY catalog.categories.id;


--
-- Name: device_compatibility_added_models; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.device_compatibility_added_models (
    brand_name text NOT NULL,
    normalized_name text NOT NULL,
    model_name text NOT NULL
);


--
-- Name: device_compatibility_group; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.device_compatibility_group (
    group_key text NOT NULL,
    frame_type text NOT NULL,
    model_name text NOT NULL,
    model_key text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT device_compatibility_group_frame_type_check CHECK ((frame_type = ANY (ARRAY['C/ARO'::text, 'S/ARO'::text])))
);


--
-- Name: device_compatibility_group_caro_v6_before_20261124; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.device_compatibility_group_caro_v6_before_20261124 (
    group_key text,
    frame_type text,
    model_name text,
    model_key text,
    created_at timestamp with time zone
);


--
-- Name: device_compatibility_group_caro_v7_before_20261124; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.device_compatibility_group_caro_v7_before_20261124 (
    group_key text,
    frame_type text,
    model_name text,
    model_key text,
    created_at timestamp with time zone
);


--
-- Name: device_compatibility_group_saro_v8_before_20261124; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.device_compatibility_group_saro_v8_before_20261124 (
    group_key text,
    frame_type text,
    model_name text,
    model_key text,
    created_at timestamp with time zone
);


--
-- Name: device_models; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.device_models (
    id bigint NOT NULL,
    brand_id bigint,
    name text NOT NULL,
    normalized_name text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: device_models_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.device_models_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: device_models_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.device_models_id_seq OWNED BY catalog.device_models.id;


--
-- Name: import_batches; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.import_batches (
    id bigint NOT NULL,
    source_type text NOT NULL,
    file_name text,
    status text DEFAULT 'PREVIEW'::text NOT NULL,
    rows_read integer DEFAULT 0 NOT NULL,
    rows_new integer DEFAULT 0 NOT NULL,
    rows_changed integer DEFAULT 0 NOT NULL,
    rows_conflict integer DEFAULT 0 NOT NULL,
    rows_error integer DEFAULT 0 NOT NULL,
    requested_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    applied_at timestamp with time zone,
    details jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT catalog_import_status_ck CHECK ((status = ANY (ARRAY['PREVIEW'::text, 'APPLIED'::text, 'REJECTED'::text, 'ERROR'::text])))
);


--
-- Name: import_batches_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.import_batches_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: import_batches_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.import_batches_id_seq OWNED BY catalog.import_batches.id;


--
-- Name: inventory_balance; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.inventory_balance (
    product_id bigint NOT NULL,
    on_hand numeric(14,3) DEFAULT 0 NOT NULL,
    reserved numeric(14,3) DEFAULT 0 NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    minimum_stock numeric(14,3),
    location_text text,
    CONSTRAINT catalog_inventory_nonnegative_ck CHECK (((on_hand >= (0)::numeric) AND (reserved >= (0)::numeric)))
);


--
-- Name: inventory_lots; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.inventory_lots (
    id bigint NOT NULL,
    product_id bigint NOT NULL,
    lot_code text NOT NULL,
    supplier_name text,
    received_at timestamp with time zone,
    cost_unit numeric(12,2),
    expires_at date,
    notes text,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: inventory_lots_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.inventory_lots_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: inventory_lots_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.inventory_lots_id_seq OWNED BY catalog.inventory_lots.id;


--
-- Name: inventory_units; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.inventory_units (
    id bigint NOT NULL,
    product_id bigint NOT NULL,
    lot_id bigint,
    internal_serial text NOT NULL,
    factory_serial text,
    factory_number text,
    status text DEFAULT 'IN_STOCK'::text NOT NULL,
    received_at timestamp with time zone,
    cost_unit numeric(12,2),
    location_text text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT catalog_inventory_unit_status_ck CHECK ((status = ANY (ARRAY['IN_STOCK'::text, 'RESERVED'::text, 'SEPARATED'::text, 'SOLD'::text, 'RETURNED'::text, 'WARRANTY'::text, 'DAMAGED'::text, 'WRITTEN_OFF'::text])))
);


--
-- Name: inventory_units_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.inventory_units_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: inventory_units_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.inventory_units_id_seq OWNED BY catalog.inventory_units.id;


--
-- Name: manufacturer_code_before_brandguard_20261124; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.manufacturer_code_before_brandguard_20261124 (
    product_id uuid,
    manufacturer_code text
);


--
-- Name: manufacturer_code_lookup; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.manufacturer_code_lookup (
    model_key text NOT NULL,
    code text NOT NULL,
    source_name text NOT NULL
);


--
-- Name: master_lists_added_aliases_20261124; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.master_lists_added_aliases_20261124 (
    device_model_id uuid NOT NULL,
    alias text NOT NULL,
    normalized_alias text NOT NULL
);


--
-- Name: master_lists_added_device_models_20261124; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.master_lists_added_device_models_20261124 (
    id uuid NOT NULL,
    brand_id uuid NOT NULL,
    name text NOT NULL,
    normalized_name text NOT NULL
);


--
-- Name: model_compatibility_inventory; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.model_compatibility_inventory (
    compatibility_key text NOT NULL,
    dataset_version text NOT NULL,
    part_type text NOT NULL,
    manufacturer_a text NOT NULL,
    model_a text NOT NULL,
    manufacturer_key_a text NOT NULL,
    model_lookup_key_a text NOT NULL,
    manufacturer_b text NOT NULL,
    model_b text NOT NULL,
    manufacturer_key_b text NOT NULL,
    model_lookup_key_b text NOT NULL,
    model_mapping_status text NOT NULL,
    evidence text DEFAULT ''::text NOT NULL,
    part_codes text DEFAULT ''::text NOT NULL,
    categories text DEFAULT ''::text NOT NULL,
    per_model_status text DEFAULT ''::text NOT NULL,
    sources text DEFAULT ''::text NOT NULL,
    evidence_class text DEFAULT ''::text NOT NULL,
    activation_status text NOT NULL,
    batch_id uuid NOT NULL,
    imported_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT model_compatibility_inventory_part_type_check CHECK ((part_type = ANY (ARRAY['screen'::text, 'battery'::text])))
);


--
-- Name: model_normalization_inventory; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.model_normalization_inventory (
    inventory_key text NOT NULL,
    manufacturer text NOT NULL,
    public_brand_name text NOT NULL,
    commercial_model text NOT NULL,
    manufacturer_key text NOT NULL,
    model_lookup_key text NOT NULL,
    normalized_public_model_name text NOT NULL,
    model_lookup_occurrences integer NOT NULL,
    technical_model_codes text DEFAULT ''::text NOT NULL,
    source_model_status text DEFAULT ''::text NOT NULL,
    battery_codes text DEFAULT ''::text NOT NULL,
    battery_code_classification text DEFAULT ''::text NOT NULL,
    battery_code_validation text DEFAULT ''::text NOT NULL,
    battery_overall_status text DEFAULT ''::text NOT NULL,
    battery_shared_groups text DEFAULT ''::text NOT NULL,
    battery_compatible_models text DEFAULT ''::text NOT NULL,
    screen_shared_groups text DEFAULT ''::text NOT NULL,
    screen_items text DEFAULT ''::text NOT NULL,
    screen_compatible_models text DEFAULT ''::text NOT NULL,
    local_sources text DEFAULT ''::text NOT NULL,
    evidence_urls text DEFAULT ''::text NOT NULL,
    observations text DEFAULT ''::text NOT NULL,
    network_generation text,
    network_status text NOT NULL,
    public_device_model_id uuid,
    device_registry_model_id uuid,
    dataset_version text NOT NULL,
    batch_id uuid NOT NULL,
    imported_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: model_normalization_runtime_audit; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.model_normalization_runtime_audit (
    audit_id bigint NOT NULL,
    batch_id uuid NOT NULL,
    operation text NOT NULL,
    product_id uuid,
    device_model_id uuid,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: model_normalization_runtime_audit_audit_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

ALTER TABLE catalog.model_normalization_runtime_audit ALTER COLUMN audit_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME catalog.model_normalization_runtime_audit_audit_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: owner_reference_reconciliations; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.owner_reference_reconciliations (
    revision text NOT NULL,
    source_sha256 text NOT NULL,
    status text NOT NULL,
    applied_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    applied_by name DEFAULT CURRENT_USER NOT NULL,
    before_products jsonb NOT NULL,
    after_products jsonb NOT NULL,
    source_mapping jsonb NOT NULL,
    reverted_at timestamp with time zone,
    CONSTRAINT owner_reference_reconciliations_source_sha256_check CHECK ((source_sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT owner_reference_reconciliations_status_check CHECK ((status = ANY (ARRAY['APPLIED'::text, 'REVERTED'::text])))
);


--
-- Name: product_aliases; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.product_aliases (
    id bigint NOT NULL,
    product_id bigint NOT NULL,
    alias text NOT NULL,
    normalized_alias text NOT NULL,
    source text DEFAULT 'MANUAL'::text NOT NULL,
    approved boolean DEFAULT true NOT NULL,
    created_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: product_aliases_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.product_aliases_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: product_aliases_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.product_aliases_id_seq OWNED BY catalog.product_aliases.id;


--
-- Name: product_attributes; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.product_attributes (
    id bigint NOT NULL,
    product_id bigint NOT NULL,
    attribute_key text NOT NULL,
    attribute_value text NOT NULL,
    source text DEFAULT 'MANUAL'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: product_attributes_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.product_attributes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: product_attributes_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.product_attributes_id_seq OWNED BY catalog.product_attributes.id;


--
-- Name: product_code_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.product_code_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: product_families; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.product_families (
    id bigint NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    category_id bigint,
    brand_id bigint,
    base_model_text text,
    active boolean DEFAULT true NOT NULL,
    created_by text,
    updated_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: product_families_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.product_families_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: product_families_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.product_families_id_seq OWNED BY catalog.product_families.id;


--
-- Name: product_field_overrides; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.product_field_overrides (
    product_id bigint NOT NULL,
    field_key text NOT NULL,
    value jsonb NOT NULL,
    active boolean DEFAULT true NOT NULL,
    reason text,
    set_by text,
    set_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT catalog_override_field_ck CHECK ((field_key = ANY (ARRAY['name'::text, 'description'::text, 'price'::text, 'availability'::text, 'active'::text])))
);


--
-- Name: product_identifiers; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.product_identifiers (
    id bigint NOT NULL,
    product_id bigint NOT NULL,
    identifier_type text NOT NULL,
    identifier_value text NOT NULL,
    is_primary boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT catalog_identifier_type_ck CHECK ((identifier_type = ANY (ARRAY['SKU'::text, 'EAN_GTIN'::text, 'BARCODE_INTERNAL'::text, 'FACTORY_PART_NUMBER'::text, 'SUPPLIER_CODE'::text, 'EXTERNAL_CODE'::text])))
);


--
-- Name: product_identifiers_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.product_identifiers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: product_identifiers_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.product_identifiers_id_seq OWNED BY catalog.product_identifiers.id;


--
-- Name: product_images; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.product_images (
    id bigint NOT NULL,
    product_id bigint NOT NULL,
    storage_path text NOT NULL,
    original_name text,
    mime_type text,
    is_primary boolean DEFAULT false NOT NULL,
    sort_order integer DEFAULT 100 NOT NULL,
    uploaded_by text,
    uploaded_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: product_images_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.product_images_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: product_images_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.product_images_id_seq OWNED BY catalog.product_images.id;


--
-- Name: product_sources; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.product_sources (
    id bigint NOT NULL,
    product_id bigint NOT NULL,
    source_type text NOT NULL,
    source_key text NOT NULL,
    source_record_id text,
    source_payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    source_hash text,
    last_synced_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: product_sources_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.product_sources_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: product_sources_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.product_sources_id_seq OWNED BY catalog.product_sources.id;


--
-- Name: products; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.products (
    id bigint NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    description text,
    category_id bigint,
    brand_id bigint,
    device_model_id bigint,
    price numeric(12,2),
    availability text DEFAULT 'Indisponível'::text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    source_managed boolean DEFAULT false NOT NULL,
    tracking_mode text DEFAULT 'QUANTITY'::text NOT NULL,
    warranty_policy_id bigint,
    created_by text,
    updated_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    stock_control_enabled boolean DEFAULT false NOT NULL,
    row_version bigint DEFAULT 1 NOT NULL,
    family_id bigint,
    variant_label text,
    CONSTRAINT catalog_product_tracking_ck CHECK ((tracking_mode = ANY (ARRAY['QUANTITY'::text, 'LOT'::text, 'SERIAL'::text])))
);


--
-- Name: products_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.products_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: products_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.products_id_seq OWNED BY catalog.products.id;


--
-- Name: stock_movements; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.stock_movements (
    id bigint NOT NULL,
    product_id bigint NOT NULL,
    movement_type text NOT NULL,
    quantity numeric(14,3) NOT NULL,
    previous_on_hand numeric(14,3) NOT NULL,
    new_on_hand numeric(14,3) NOT NULL,
    reason text,
    reference_type text,
    reference_id text,
    actor text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT catalog_stock_movement_type_ck CHECK ((movement_type = ANY (ARRAY['REPLENISH'::text, 'SALE'::text, 'RETURN'::text, 'ADJUSTMENT'::text, 'LOSS'::text, 'RESERVATION'::text, 'RESERVATION_RELEASE'::text, 'TRANSFER'::text])))
);


--
-- Name: stock_movements_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.stock_movements_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: stock_movements_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.stock_movements_id_seq OWNED BY catalog.stock_movements.id;


--
-- Name: sync_conflicts; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.sync_conflicts (
    id bigint NOT NULL,
    product_id bigint,
    source_type text NOT NULL,
    field_key text NOT NULL,
    source_value jsonb,
    system_value jsonb,
    status text DEFAULT 'OPEN'::text NOT NULL,
    detected_at timestamp with time zone DEFAULT now() NOT NULL,
    resolved_at timestamp with time zone,
    resolved_by text,
    resolution text,
    CONSTRAINT catalog_sync_conflict_status_ck CHECK ((status = ANY (ARRAY['OPEN'::text, 'RESOLVED'::text, 'IGNORED'::text])))
);


--
-- Name: sync_conflicts_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.sync_conflicts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: sync_conflicts_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.sync_conflicts_id_seq OWNED BY catalog.sync_conflicts.id;


--
-- Name: sync_outbox; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.sync_outbox (
    id bigint NOT NULL,
    product_id bigint,
    source_type text NOT NULL,
    field_key text NOT NULL,
    old_value jsonb,
    new_value jsonb,
    status text DEFAULT 'PENDING'::text NOT NULL,
    requested_by text,
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    processed_at timestamp with time zone,
    error_text text,
    CONSTRAINT catalog_sync_outbox_status_ck CHECK ((status = ANY (ARRAY['PENDING'::text, 'SENT'::text, 'CONFIRMED'::text, 'CONFLICT'::text, 'ERROR'::text, 'CANCELLED'::text])))
);


--
-- Name: sync_outbox_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.sync_outbox_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: sync_outbox_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.sync_outbox_id_seq OWNED BY catalog.sync_outbox.id;


--
-- Name: unit_events; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.unit_events (
    id bigint NOT NULL,
    unit_id bigint NOT NULL,
    event_type text NOT NULL,
    actor text,
    reference_type text,
    reference_id text,
    notes text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: unit_events_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.unit_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: unit_events_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.unit_events_id_seq OWNED BY catalog.unit_events.id;


--
-- Name: bot_model_code_brands; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bot_model_code_brands (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    code text NOT NULL,
    brand text NOT NULL,
    model text,
    active boolean DEFAULT true NOT NULL,
    note text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: brands; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.brands (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: device_models; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.device_models (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    brand_id uuid NOT NULL,
    name text NOT NULL,
    normalized_name text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    network_generation text,
    CONSTRAINT device_models_network_generation_check CHECK (((network_generation IS NULL) OR (network_generation = ANY (ARRAY['2G'::text, '3G'::text, '4G'::text, '5G'::text]))))
);


--
-- Name: product_attributes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.product_attributes (
    product_id uuid NOT NULL,
    chave text NOT NULL,
    valor text NOT NULL,
    categoria_id uuid,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: product_categories; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.product_categories (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    parent_id uuid,
    description text,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    bot_enabled boolean DEFAULT false NOT NULL,
    normalization_tags text[] DEFAULT ARRAY[]::text[] NOT NULL,
    minimum_stock_default numeric(14,3),
    monitor_stock boolean DEFAULT false NOT NULL,
    CONSTRAINT product_categories_minimum_stock_default_nonnegative CHECK (((minimum_stock_default IS NULL) OR (minimum_stock_default >= (0)::numeric)))
);


--
-- Name: product_device_models; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.product_device_models (
    product_id uuid NOT NULL,
    device_model_id uuid NOT NULL
);


--
-- Name: products_product_code_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.products_product_code_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: products; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.products (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    sku text,
    name text NOT NULL,
    description text,
    category_id uuid,
    brand_id uuid,
    manufacturer_id uuid,
    quality_level_id uuid,
    unit text DEFAULT 'unidade'::text NOT NULL,
    cost numeric(14,2),
    price numeric(14,2),
    stock_quantity numeric(14,3) DEFAULT 0 NOT NULL,
    minimum_stock numeric(14,3) DEFAULT 0 NOT NULL,
    active boolean DEFAULT true NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    frame_type text,
    availability_label text,
    product_code text DEFAULT ('AP-'::text || lpad((nextval('public.products_product_code_seq'::regclass))::text, 8, '0'::text)) NOT NULL,
    barcode text,
    stock_counted_at timestamp with time zone,
    commercial_name text,
    supplier_code text,
    manufacturer_code text,
    classe text,
    shopping_monitored boolean,
    CONSTRAINT products_frame_type_check CHECK (((frame_type IS NULL) OR (frame_type = ANY (ARRAY['com_aro'::text, 'sem_aro'::text, 'nao_aplica'::text]))))
);


--
-- Name: v_aparelhos_catalogo; Type: VIEW; Schema: catalog; Owner: -
--

CREATE VIEW catalog.v_aparelhos_catalogo AS
 SELECT DISTINCT ON (p.id) (p.id)::text AS produto_id,
    NULLIF(btrim(p.sku), ''::text) AS codigo_interno,
    b.name AS marca,
        CASE
            WHEN (COALESCE(fb.code, ml.code) IS NOT NULL) THEN (((('FRONTAL '::text || regexp_replace(btrim(dm.name), '(?i)\\s+(CHINA|INCEL|INCELL|OLED|WEFIX|ORIGINAL|NACIONAL|PREMIUM|PRIME|GOLD|VEZR|MECANIC|MECHANIC|VIVID|NN|UUF|C/ARO|S/ARO|COM ARO|SEM ARO|BORDA FINA|BORDA GROSSA|PRETO|BRANCO|AZUL|VERDE|VERMELHO|ROSA|DOURADO|PRATA|ROXO|CINZA).*$'::text, ''::text)) || ' ('::text) || COALESCE(fb.code, ml.code)) || ')'::text)
            ELSE ('FRONTAL '::text || btrim(dm.name))
        END AS modelo,
    COALESCE(fb.code, ml.code) AS codigo_fabricante,
        CASE
            WHEN ((p.name ~* '(^|[^a-z0-9])5g([^a-z0-9]|$)'::text) OR (dm.name ~* '(^|[^a-z0-9])5g([^a-z0-9]|$)'::text)) THEN '5G'::text
            WHEN ((p.name ~* '(^|[^a-z0-9])4g([^a-z0-9]|$)'::text) OR (dm.name ~* '(^|[^a-z0-9])4g([^a-z0-9]|$)'::text)) THEN '4G'::text
            ELSE NULLIF(btrim(dm.network_generation), ''::text)
        END AS rede,
    COALESCE(NULLIF(btrim((p.metadata ->> 'cor'::text)), ''::text), ( SELECT a.valor
           FROM public.product_attributes a
          WHERE ((a.product_id = p.id) AND (lower(a.chave) = 'cor'::text))
         LIMIT 1)) AS cor,
    NULLIF(btrim(concat_ws('/'::text,
        CASE
            WHEN (p.name ~* '(^|[^a-z0-9])china([^a-z0-9]|$)'::text) THEN 'CHINA'::text
            ELSE NULL::text
        END,
        CASE
            WHEN (p.name ~* '(^|[^a-z0-9])incell?([^a-z0-9]|$)'::text) THEN 'INCEL'::text
            ELSE NULL::text
        END,
        CASE
            WHEN (p.name ~* '(^|[^a-z0-9])oled([^a-z0-9]|$)'::text) THEN 'OLED'::text
            ELSE NULL::text
        END,
        CASE
            WHEN (p.name ~* '(^|[^a-z0-9])wefix([^a-z0-9]|$)'::text) THEN 'WEFIX'::text
            ELSE NULL::text
        END,
        CASE
            WHEN (p.name ~* '(^|[^a-z0-9])original([^a-z0-9]|$)'::text) THEN 'ORIGINAL'::text
            ELSE NULL::text
        END,
        CASE
            WHEN (p.name ~* '(^|[^a-z0-9])nacional([^a-z0-9]|$)'::text) THEN 'NACIONAL'::text
            ELSE NULL::text
        END,
        CASE
            WHEN (p.name ~* '(^|[^a-z0-9])(mecanic|mechanic)([^a-z0-9]|$)'::text) THEN 'MECANIC'::text
            ELSE NULL::text
        END,
        CASE
            WHEN (p.name ~* '(^|[^a-z0-9])gold([^a-z0-9]|$)'::text) THEN 'GOLD'::text
            ELSE NULL::text
        END,
        CASE
            WHEN (p.name ~* '(^|[^a-z0-9])vezr([^a-z0-9]|$)'::text) THEN 'VEZR'::text
            ELSE NULL::text
        END)), ''::text) AS qualidade_fornecedor,
        CASE
            WHEN (p.name ~* '(c\\s*/?\\s*aro|com\\s+aro)'::text) THEN 'C/ARO'::text
            WHEN (p.name ~* '(s\\s*/?\\s*aro|sem\\s+aro)'::text) THEN 'S/ARO'::text
            ELSE NULL::text
        END AS aro,
    p.price AS valor,
    p.availability_label AS disponibilidade,
    p.active AS ativo
   FROM ((((((public.products p
     JOIN public.product_categories c ON (((c.id = p.category_id) AND (c.name = 'Telas/Frontais'::text))))
     LEFT JOIN public.product_device_models pdm ON ((pdm.product_id = p.id)))
     LEFT JOIN public.device_models dm ON ((dm.id = pdm.device_model_id)))
     LEFT JOIN public.brands b ON ((b.id = p.brand_id)))
     LEFT JOIN public.bot_model_code_brands fb ON (((lower(btrim(fb.brand)) = lower(b.name)) AND (upper(btrim(fb.model)) = upper(regexp_replace(btrim(dm.name), '(?i)\\s+(CHINA|INCEL|INCELL|OLED|WEFIX|ORIGINAL|NACIONAL|PREMIUM|PRIME|GOLD|VEZR|MECANIC|MECHANIC|VIVID|NN|UUF|C/ARO|S/ARO|BORDA FINA|BORDA GROSSA|PRETO|BRANCO|AZUL|VERDE|VERMELHO|ROSA|DOURADO|PRATA|ROXO|CINZA).*$'::text, ''::text))))))
     LEFT JOIN LATERAL ( SELECT l.code
           FROM catalog.manufacturer_code_lookup l
          WHERE (lower(l.model_key) = lower(btrim(dm.normalized_name)))
         LIMIT 1) ml ON (true))
  WHERE (p.active = true)
  ORDER BY p.id, dm.name;


--
-- Name: warranty_policies; Type: TABLE; Schema: catalog; Owner: -
--

CREATE TABLE catalog.warranty_policies (
    id bigint NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    duration_value integer NOT NULL,
    duration_unit text NOT NULL,
    starts_on text DEFAULT 'SALE'::text NOT NULL,
    notes text,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT catalog_warranty_duration_ck CHECK ((duration_value > 0)),
    CONSTRAINT catalog_warranty_starts_ck CHECK ((starts_on = ANY (ARRAY['SALE'::text, 'PICKUP'::text, 'DELIVERY'::text]))),
    CONSTRAINT catalog_warranty_unit_ck CHECK ((duration_unit = ANY (ARRAY['DAY'::text, 'MONTH'::text])))
);


--
-- Name: v_products_effective; Type: VIEW; Schema: catalog; Owner: -
--

CREATE VIEW catalog.v_products_effective AS
 SELECT p.id,
    p.code,
    COALESCE(( SELECT (o.value #>> '{}'::text[])
           FROM catalog.product_field_overrides o
          WHERE ((o.product_id = p.id) AND (o.field_key = 'name'::text) AND o.active)), p.name) AS name,
    COALESCE(( SELECT (o.value #>> '{}'::text[])
           FROM catalog.product_field_overrides o
          WHERE ((o.product_id = p.id) AND (o.field_key = 'description'::text) AND o.active)), p.description) AS description,
    p.category_id,
    c.name AS category_name,
    p.brand_id,
    b.name AS brand_name,
    p.device_model_id,
    dm.name AS model_name,
    COALESCE(( SELECT ((o.value #>> '{}'::text[]))::numeric AS "numeric"
           FROM catalog.product_field_overrides o
          WHERE ((o.product_id = p.id) AND (o.field_key = 'price'::text) AND o.active)), p.price) AS price,
    COALESCE(( SELECT (o.value #>> '{}'::text[])
           FROM catalog.product_field_overrides o
          WHERE ((o.product_id = p.id) AND (o.field_key = 'availability'::text) AND o.active)), p.availability) AS availability,
    COALESCE(( SELECT ((o.value #>> '{}'::text[]))::boolean AS bool
           FROM catalog.product_field_overrides o
          WHERE ((o.product_id = p.id) AND (o.field_key = 'active'::text) AND o.active)), p.active) AS active,
    p.source_managed,
    p.tracking_mode,
    p.warranty_policy_id,
    wp.name AS warranty_name,
    wp.duration_value AS warranty_duration_value,
    wp.duration_unit AS warranty_duration_unit,
    COALESCE(ib.on_hand, (0)::numeric) AS stock_on_hand,
    COALESCE(ib.reserved, (0)::numeric) AS stock_reserved,
    GREATEST((COALESCE(ib.on_hand, (0)::numeric) - COALESCE(ib.reserved, (0)::numeric)), (0)::numeric) AS stock_available,
    p.created_at,
    p.updated_at,
    ( SELECT string_agg(DISTINCT s.source_type, ', '::text ORDER BY s.source_type) AS string_agg
           FROM catalog.product_sources s
          WHERE (s.product_id = p.id)) AS sources
   FROM (((((catalog.products p
     LEFT JOIN catalog.categories c ON ((c.id = p.category_id)))
     LEFT JOIN catalog.brands b ON ((b.id = p.brand_id)))
     LEFT JOIN catalog.device_models dm ON ((dm.id = p.device_model_id)))
     LEFT JOIN catalog.warranty_policies wp ON ((wp.id = p.warranty_policy_id)))
     LEFT JOIN catalog.inventory_balance ib ON ((ib.product_id = p.id)));


--
-- Name: v_bot_products; Type: VIEW; Schema: catalog; Owner: -
--

CREATE VIEW catalog.v_bot_products AS
 SELECT id,
    category_name AS categoria,
    brand_name AS marca,
    model_name AS modelo,
    COALESCE(description, name) AS descricao,
    price AS preco,
    availability AS disponibilidade,
    active AS ativo,
    'CATALOG_MASTER'::text AS fonte,
    ('catalog.products:'::text || (id)::text) AS chave_fonte,
    created_at AS criado_em,
    updated_at AS atualizado_em
   FROM catalog.v_products_effective v;


--
-- Name: manufacturers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.manufacturers (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: quality_levels; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.quality_levels (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    description text,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: v_bot_products_live; Type: VIEW; Schema: catalog; Owner: -
--

CREATE VIEW catalog.v_bot_products_live AS
 WITH compat_cache_products AS (
         SELECT p_1.id,
                CASE
                    WHEN ((COALESCE(p_1.frame_type, ''::text) = 'com_aro'::text) OR (COALESCE((p_1.metadata ->> 'frame_edge'::text), ''::text) = 'com_aro'::text) OR (COALESCE(p_1.name, ''::text) ~* '(c\s*/?\s*aro|com\s+aro)'::text) OR (COALESCE(p_1.description, ''::text) ~* '(c\s*/?\s*aro|com\s+aro)'::text)) THEN 'C/ARO'::text
                    WHEN ((COALESCE(p_1.frame_type, ''::text) = 'sem_aro'::text) OR (COALESCE((p_1.metadata ->> 'frame_edge'::text), ''::text) = 'sem_aro'::text) OR (COALESCE(p_1.name, ''::text) ~* '(s\s*/?\s*aro|sem\s+aro)'::text) OR (COALESCE(p_1.description, ''::text) ~* '(s\s*/?\s*aro|sem\s+aro)'::text)) THEN 'S/ARO'::text
                    ELSE NULL::text
                END AS frame_type
           FROM (public.products p_1
             JOIN catalog.bot_compat_resolvida r ON ((r.product_id = p_1.id)))
          WHERE (NULLIF(btrim(r.compatibilidades), ''::text) IS NOT NULL)
        ), compat_model_bases AS (
         SELECT DISTINCT pdm.product_id,
            catalog.compatibility_model_key(dm_1.name) AS model_key
           FROM ((public.product_device_models pdm
             JOIN public.device_models dm_1 ON ((dm_1.id = pdm.device_model_id)))
             JOIN compat_cache_products cp ON ((cp.id = pdm.product_id)))
        ), compat_cache_group_members AS (
         SELECT DISTINCT b.product_id,
            g.model_name,
            lower(regexp_replace(regexp_replace(btrim(g.model_name), '\s*/\s*'::text, ' / '::text, 'g'::text), '\s+'::text, ' '::text, 'g'::text)) AS normalized_model
           FROM ((compat_model_bases b
             JOIN compat_cache_products cp ON (((cp.id = b.product_id) AND (cp.frame_type IS NOT NULL))))
             JOIN catalog.device_compatibility_group g ON (((g.model_key = b.model_key) AND (g.frame_type = cp.frame_type))))
          WHERE (NULLIF(btrim(g.model_name), ''::text) IS NOT NULL)
        ), compat_cache_group_rollup AS (
         SELECT compat_cache_group_members.product_id,
            string_agg(compat_cache_group_members.model_name, ' / '::text ORDER BY compat_cache_group_members.model_name) AS modelos
           FROM compat_cache_group_members
          GROUP BY compat_cache_group_members.product_id
        ), compat_direct_candidates AS (
         SELECT DISTINCT pdm.product_id,
            dm_1.name AS model,
            COALESCE(b.name, ''::text) AS brand_sort,
            lower(regexp_replace(regexp_replace(btrim(dm_1.name), '\s*/\s*'::text, ' / '::text, 'g'::text), '\s+'::text, ' '::text, 'g'::text)) AS normalized_model
           FROM ((public.product_device_models pdm
             JOIN public.device_models dm_1 ON ((dm_1.id = pdm.device_model_id)))
             LEFT JOIN public.brands b ON ((b.id = dm_1.brand_id)))
          WHERE (NULLIF(btrim(dm_1.name), ''::text) IS NOT NULL)
        ), compat_direct_ranked AS (
         SELECT compat_direct_candidates.product_id,
            compat_direct_candidates.model,
            compat_direct_candidates.brand_sort,
            compat_direct_candidates.normalized_model,
            row_number() OVER (PARTITION BY compat_direct_candidates.product_id, compat_direct_candidates.normalized_model ORDER BY compat_direct_candidates.brand_sort, compat_direct_candidates.model) AS duplicate_rank
           FROM compat_direct_candidates
        ), compat_direct_dedup AS (
         SELECT compat_direct_ranked.product_id,
            compat_direct_ranked.model,
            compat_direct_ranked.brand_sort,
            compat_direct_ranked.normalized_model
           FROM compat_direct_ranked
          WHERE (compat_direct_ranked.duplicate_rank = 1)
        ), compat_direct_missing AS (
         SELECT d.product_id,
            string_agg(d.model, ' / '::text ORDER BY d.brand_sort, d.model) AS modelos
           FROM ((compat_direct_dedup d
             LEFT JOIN catalog.bot_compat_resolvida r ON ((r.product_id = d.product_id)))
             LEFT JOIN compat_cache_group_members gm ON (((gm.product_id = d.product_id) AND (gm.normalized_model = d.normalized_model))))
          WHERE ((NULLIF(btrim(r.compatibilidades), ''::text) IS NULL) OR (gm.product_id IS NULL))
          GROUP BY d.product_id
        ), compat_ids AS (
         SELECT bot_compat_resolvida.product_id
           FROM catalog.bot_compat_resolvida
          WHERE (NULLIF(btrim(bot_compat_resolvida.compatibilidades), ''::text) IS NOT NULL)
        UNION
         SELECT compat_direct_dedup.product_id
           FROM compat_direct_dedup
        ), compat_base AS (
         SELECT ids.product_id,
                CASE
                    WHEN ((NULLIF(btrim(r.compatibilidades), ''::text) IS NOT NULL) AND (NOT (r.compatibilidades IS DISTINCT FROM gr.modelos))) THEN r.compatibilidades
                    ELSE gr.modelos
                END AS cache_modelos,
            m.modelos AS direct_modelos
           FROM (((compat_ids ids
             LEFT JOIN catalog.bot_compat_resolvida r ON ((r.product_id = ids.product_id)))
             LEFT JOIN compat_cache_group_rollup gr ON ((gr.product_id = ids.product_id)))
             LEFT JOIN compat_direct_missing m ON ((m.product_id = ids.product_id)))
        ), compat_merged AS (
         SELECT compat_base.product_id,
                CASE
                    WHEN ((NULLIF(btrim(compat_base.cache_modelos), ''::text) IS NOT NULL) AND (NULLIF(btrim(compat_base.direct_modelos), ''::text) IS NOT NULL)) THEN ((compat_base.cache_modelos || ' / '::text) || compat_base.direct_modelos)
                    ELSE COALESCE(NULLIF(btrim(compat_base.cache_modelos), ''::text), compat_base.direct_modelos, ''::text)
                END AS modelos
           FROM compat_base
        )
 SELECT p.id,
        CASE
            WHEN (lower(c.name) = ANY (ARRAY['telas/frontais'::text, 'telas'::text, 'tela'::text, 'frontais'::text, 'display'::text, 'modulo'::text, 'módulo'::text])) THEN 'tela'::text
            WHEN (lower(c.name) = ANY (ARRAY['baterias'::text, 'bateria'::text, 'bat'::text])) THEN 'bateria'::text
            ELSE c.name
        END AS categoria,
    COALESCE(db.name, dm.brand_name) AS marca,
    COALESCE(dm.name, p.name) AS modelo,
    concat_ws(' '::text,
        CASE
            WHEN ((NULLIF(btrim(p.name), ''::text) IS NULL) OR (strpos(lower(concat_ws(' '::text, p.description, p.commercial_name, ( SELECT string_agg(tags.tag, ', '::text ORDER BY tags.tag) AS string_agg
               FROM jsonb_array_elements_text(
                    CASE
                        WHEN (jsonb_typeof((p.metadata -> 'search_tags'::text)) = 'array'::text) THEN (p.metadata -> 'search_tags'::text)
                        ELSE '[]'::jsonb
                    END) tags(tag)), q.name, mfr.name, (p.metadata ->> 'frame_color'::text), (p.metadata ->> 'frame_edge'::text), (p.metadata ->> 'battery_model_code'::text))), lower(btrim(p.name))) > 0)) THEN NULL::text
            ELSE p.name
        END, p.description, p.commercial_name, ( SELECT string_agg(tags.tag, ', '::text ORDER BY tags.tag) AS string_agg
           FROM jsonb_array_elements_text(
                CASE
                    WHEN (jsonb_typeof((p.metadata -> 'search_tags'::text)) = 'array'::text) THEN (p.metadata -> 'search_tags'::text)
                    ELSE '[]'::jsonb
                END) tags(tag)), q.name, mfr.name, (p.metadata ->> 'frame_color'::text), (p.metadata ->> 'frame_edge'::text), (p.metadata ->> 'battery_model_code'::text)) AS descricao,
    p.price AS preco,
    p.availability_label AS disponibilidade,
    (p.active AND COALESCE(c.active, true) AND COALESCE(c.bot_enabled, true) AND catalog.bot_product_visible(p.id)) AS ativo,
    'CATALOG_LIVE'::text AS fonte,
    ('public.products:'::text || (p.id)::text) AS chave_fonte,
    p.created_at AS criado_em,
    p.updated_at AS atualizado_em,
    COALESCE(cm.modelos, ''::text) AS compatibilidades,
    p.manufacturer_code
   FROM ((((((public.products p
     LEFT JOIN public.product_categories c ON ((c.id = p.category_id)))
     LEFT JOIN public.brands db ON ((db.id = p.brand_id)))
     LEFT JOIN public.quality_levels q ON ((q.id = p.quality_level_id)))
     LEFT JOIN public.manufacturers mfr ON ((mfr.id = p.manufacturer_id)))
     LEFT JOIN compat_merged cm ON ((cm.product_id = p.id)))
     LEFT JOIN LATERAL ( SELECT d.name,
            b.name AS brand_name
           FROM ((public.product_device_models pdm
             JOIN public.device_models d ON ((d.id = pdm.device_model_id)))
             LEFT JOIN public.brands b ON ((b.id = d.brand_id)))
          WHERE (pdm.product_id = p.id)
          ORDER BY b.name, d.name
         LIMIT 1) dm ON (true));


--
-- Name: produtos; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.produtos (
    id bigint NOT NULL,
    categoria character varying(50) NOT NULL,
    marca character varying(100) NOT NULL,
    modelo character varying(150),
    descricao text NOT NULL,
    preco numeric(12,2),
    disponibilidade character varying(20) NOT NULL,
    fonte character varying(50) DEFAULT 'google_sheets'::character varying NOT NULL,
    chave_fonte character varying(255),
    ativo boolean DEFAULT true NOT NULL,
    criado_em timestamp without time zone DEFAULT now() NOT NULL,
    atualizado_em timestamp without time zone DEFAULT now() NOT NULL
);


--
-- Name: v_legacy_source_parity; Type: VIEW; Schema: catalog; Owner: -
--

CREATE VIEW catalog.v_legacy_source_parity AS
 SELECT lp.id AS legacy_id,
    lp.descricao AS legacy_name,
    cp.id AS catalog_product_id,
    cp.code,
    ((NOT (cp.name IS DISTINCT FROM lp.descricao)) AND (NOT (cp.price IS DISTINCT FROM lp.preco)) AND (NOT (cp.availability IS DISTINCT FROM (lp.disponibilidade)::text)) AND (NOT (cp.active IS DISTINCT FROM lp.ativo)) AND (catalog.norm_text(cb.name) = catalog.norm_text((lp.marca)::text)) AND (catalog.norm_text(cdm.name) = catalog.norm_text((lp.modelo)::text)) AND (catalog.norm_text(cc.name) = catalog.norm_text((lp.categoria)::text))) AS source_equal
   FROM (((((public.produtos lp
     LEFT JOIN catalog.product_sources ps ON (((ps.source_type = 'GOOGLE_SHEETS_TELAS'::text) AND (ps.source_key = COALESCE(NULLIF((lp.chave_fonte)::text, ''::text), ('public.produtos:'::text || (lp.id)::text))))))
     LEFT JOIN catalog.products cp ON ((cp.id = ps.product_id)))
     LEFT JOIN catalog.categories cc ON ((cc.id = cp.category_id)))
     LEFT JOIN catalog.brands cb ON ((cb.id = cp.brand_id)))
     LEFT JOIN catalog.device_models cdm ON ((cdm.id = cp.device_model_id)));


--
-- Name: v_produtos_unificados; Type: VIEW; Schema: catalog; Owner: -
--

CREATE VIEW catalog.v_produtos_unificados AS
 SELECT u.grupo,
    u.nome AS nome_unificado,
    u.modelos,
    u.acabamento,
    u.categoria,
    count(*) AS produtos_no_grupo,
    array_agg(p.id ORDER BY p.id) AS product_ids
   FROM (public.products p
     CROSS JOIN LATERAL catalog.produto_unificado_dados(p.id) u(grupo, nome, modelos, acabamento, categoria))
  WHERE p.active
  GROUP BY u.grupo, u.nome, u.modelos, u.acabamento, u.categoria;


--
-- Name: warranty_policies_id_seq; Type: SEQUENCE; Schema: catalog; Owner: -
--

CREATE SEQUENCE catalog.warranty_policies_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: warranty_policies_id_seq; Type: SEQUENCE OWNED BY; Schema: catalog; Owner: -
--

ALTER SEQUENCE catalog.warranty_policies_id_seq OWNED BY catalog.warranty_policies.id;


--
-- Name: brands; Type: TABLE; Schema: device_registry; Owner: -
--

CREATE TABLE device_registry.brands (
    brand_id uuid NOT NULL,
    brand_key text NOT NULL,
    name text NOT NULL,
    legacy_brand_ids jsonb NOT NULL,
    source_urls jsonb NOT NULL,
    payload jsonb NOT NULL,
    batch_id uuid NOT NULL
);


--
-- Name: import_batches; Type: TABLE; Schema: device_registry; Owner: -
--

CREATE TABLE device_registry.import_batches (
    batch_id uuid NOT NULL,
    payload_sha256 text NOT NULL,
    source_sha256 jsonb NOT NULL,
    raw_payload jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: legacy_map; Type: TABLE; Schema: device_registry; Owner: -
--

CREATE TABLE device_registry.legacy_map (
    legacy_id uuid NOT NULL,
    legacy_model_id uuid NOT NULL,
    brand_id uuid,
    label_literal text NOT NULL,
    status text NOT NULL,
    model_ids jsonb NOT NULL,
    reason text,
    payload jsonb NOT NULL,
    batch_id uuid NOT NULL,
    CONSTRAINT legacy_map_status_check CHECK ((status = ANY (ARRAY['verified'::text, 'catalog_candidate'::text, 'candidate'::text, 'pending'::text, 'ambiguous'::text, 'not_device'::text])))
);


--
-- Name: models; Type: TABLE; Schema: device_registry; Owner: -
--

CREATE TABLE device_registry.models (
    model_id uuid NOT NULL,
    brand_id uuid NOT NULL,
    model_key text NOT NULL,
    commercial_name text NOT NULL,
    device_kind text,
    variant_label text,
    verification_status text NOT NULL,
    source_urls jsonb NOT NULL,
    payload jsonb NOT NULL,
    batch_id uuid NOT NULL,
    CONSTRAINT models_verification_status_check CHECK ((verification_status = ANY (ARRAY['verified'::text, 'catalog_candidate'::text, 'candidate'::text, 'pending'::text, 'ambiguous'::text, 'not_device'::text])))
);


--
-- Name: technical_codes; Type: TABLE; Schema: device_registry; Owner: -
--

CREATE TABLE device_registry.technical_codes (
    code_id uuid NOT NULL,
    model_id uuid NOT NULL,
    code_literal text NOT NULL,
    region text,
    source_url text NOT NULL,
    evidence_excerpt text NOT NULL,
    retrieved_utc text NOT NULL,
    verification_status text NOT NULL,
    payload jsonb NOT NULL,
    batch_id uuid NOT NULL,
    CONSTRAINT technical_codes_verification_status_check CHECK ((verification_status = 'official'::text))
);


--
-- Name: ap_contacts; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.ap_contacts (
    id bigint NOT NULL,
    source text NOT NULL,
    channel text NOT NULL,
    peer text NOT NULL,
    received timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    route text DEFAULT 'BOT'::text NOT NULL,
    greeting boolean NOT NULL,
    attempted timestamp with time zone
);


--
-- Name: ap_delivery; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.ap_delivery (
    id bigint NOT NULL,
    contact bigint,
    sent timestamp with time zone DEFAULT clock_timestamp(),
    message_id text,
    ack smallint,
    checks integer DEFAULT 0,
    next_check timestamp with time zone DEFAULT now(),
    delivered timestamp with time zone,
    greeted boolean,
    fallback boolean
);


--
-- Name: ap_history; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.ap_history (
    id bigint NOT NULL,
    occurred timestamp with time zone DEFAULT clock_timestamp(),
    origin text,
    operation text,
    channel text,
    peer text,
    previous text,
    current_mode text,
    pending bigint
);


--
-- Name: help_pendings; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.help_pendings (
    id bigint NOT NULL,
    help_code text,
    attendance_id bigint NOT NULL,
    client_id bigint,
    phone_e164 text,
    client_name_snapshot text NOT NULL,
    session text NOT NULL,
    chat_id text NOT NULL,
    request_text text NOT NULL,
    request_fingerprint text NOT NULL,
    fallback_text text NOT NULL,
    status text DEFAULT 'OPEN'::text NOT NULL,
    assigned_to text,
    assigned_at timestamp with time zone,
    resolved_by text,
    resolved_at timestamp with time zone,
    help_sent_at timestamp with time zone,
    last_followup_at timestamp with time zone,
    followup_count bigint DEFAULT 0 NOT NULL,
    last_realert_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    alert_due_at timestamp with time zone,
    alert_canceled_at timestamp with time zone,
    alert_group_chat_id text,
    alert_group_session text,
    alert_message_id text,
    assigned_wa_id text,
    human_mode boolean DEFAULT false NOT NULL,
    human_taken_at timestamp with time zone,
    human_last_reply_at timestamp with time zone,
    last_group_message_at timestamp with time zone,
    CONSTRAINT ops_help_phone_format CHECK (((phone_e164 IS NULL) OR (phone_e164 ~ '^\+[0-9]{8,20}$'::text))),
    CONSTRAINT ops_help_status_valid CHECK ((status = ANY (ARRAY['OPEN'::text, 'IN_PROGRESS'::text, 'RESOLVED'::text, 'IGNORED'::text])))
);


--
-- Name: ap_alerts; Type: VIEW; Schema: ops; Owner: -
--

CREATE VIEW ops.ap_alerts AS
 SELECT 'HELP'::text AS kind,
    ap_history.pending AS ref,
    ap_history.occurred AS stamp
   FROM ops.ap_history
  WHERE ((ap_history.origin = 'help_pendings'::text) AND (ap_history.operation = 'INSERT'::text) AND ((ap_history.current_mode ~~ 'OPEN:%'::text) OR (ap_history.current_mode IS NULL)))
UNION ALL
 SELECT
        CASE
            WHEN (c.attempted IS NULL) THEN 'SILENCIO'::text
            ELSE 'ENVIO_INCERTO'::text
        END AS kind,
    c.id AS ref,
    (c.received + '00:00:30'::interval) AS stamp
   FROM ops.ap_contacts c
  WHERE (((c.route <> ALL (ARRAY['HUMAN'::text, 'GUARD'::text])) OR (c.attempted IS NOT NULL) OR ((c.route = 'HUMAN'::text) AND c.greeting)) AND (c.received < (now() - '00:00:30'::interval)) AND (NOT (EXISTS ( SELECT
           FROM ops.ap_delivery d
          WHERE ((d.contact = c.id) AND (d.message_id IS NOT NULL))))))
UNION ALL
 SELECT 'SEM_CONFIRMACAO'::text AS kind,
    ap_delivery.id AS ref,
    (ap_delivery.sent + '00:05:00'::interval) AS stamp
   FROM ops.ap_delivery
  WHERE ((ap_delivery.delivered IS NULL) AND (ap_delivery.message_id IS NOT NULL) AND (ap_delivery.sent < (now() - '00:05:00'::interval)))
UNION ALL
 SELECT 'PAUSA_AUTO'::text AS kind,
    ap_contacts.id AS ref,
    ap_contacts.received AS stamp
   FROM ops.ap_contacts
  WHERE ((ap_contacts.route = 'AUTO'::text) AND (NOT ap_contacts.greeting))
UNION ALL
 SELECT 'FALLBACK_SEM_HELP'::text AS kind,
    c.id AS ref,
    (c.received + '00:02:00'::interval) AS stamp
   FROM ops.ap_contacts c
  WHERE ((c.received < (now() - '00:02:00'::interval)) AND (EXISTS ( SELECT
           FROM ops.ap_delivery d
          WHERE ((d.contact = c.id) AND d.fallback))) AND (NOT (EXISTS ( SELECT
           FROM ops.help_pendings p
          WHERE ((p.session = c.channel) AND (p.chat_id = c.peer) AND ((p.created_at >= (c.received - '00:00:15'::interval)) AND (p.created_at <= (c.received + '00:02:00'::interval))))))));


--
-- Name: ap_contacts_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

ALTER TABLE ops.ap_contacts ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME ops.ap_contacts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: ap_delivery_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

ALTER TABLE ops.ap_delivery ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME ops.ap_delivery_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: ap_history_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

ALTER TABLE ops.ap_history ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME ops.ap_history_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: attendance_messages; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.attendance_messages (
    id bigint NOT NULL,
    attendance_id bigint NOT NULL,
    source_key text NOT NULL,
    direction text NOT NULL,
    message_kind text NOT NULL,
    reaction_type text,
    message_text text,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ops_attendance_direction_valid CHECK ((direction = ANY (ARRAY['IN'::text, 'OUT'::text]))),
    CONSTRAINT ops_attendance_message_kind_valid CHECK ((message_kind = ANY (ARRAY['CUSTOMER_MESSAGE'::text, 'BOT_RESPONSE'::text, 'HUMAN_REPLY'::text, 'FALLBACK_HUMAN'::text, 'UNAVAILABLE'::text, 'THANKS_REPLY'::text, 'ACK_REPLY'::text, 'SYSTEM'::text]))),
    CONSTRAINT ops_attendance_message_reaction_valid CHECK (((reaction_type IS NULL) OR (reaction_type = ANY (ARRAY['THANKS'::text, 'ACK_WAIT'::text, 'FOLLOW_UP'::text, 'NEW_QUERY'::text, 'OTHER'::text]))))
);


--
-- Name: attendance_messages_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.attendance_messages_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: attendance_messages_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.attendance_messages_id_seq OWNED BY ops.attendance_messages.id;


--
-- Name: attendance_settings; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.attendance_settings (
    setting_key text NOT NULL,
    setting_value jsonb NOT NULL,
    description text NOT NULL,
    updated_by text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: attendances; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.attendances (
    id bigint NOT NULL,
    client_id bigint,
    phone_e164 text,
    session text NOT NULL,
    chat_id text NOT NULL,
    status text DEFAULT 'OPEN'::text NOT NULL,
    current_state text DEFAULT 'NORMAL'::text NOT NULL,
    last_reaction text,
    commercial_stage text DEFAULT 'NONE'::text NOT NULL,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    last_activity_at timestamp with time zone DEFAULT now() NOT NULL,
    pending_since timestamp with time zone,
    closed_at timestamp with time zone,
    inbound_count bigint DEFAULT 0 NOT NULL,
    outbound_count bigint DEFAULT 0 NOT NULL,
    fallback_count bigint DEFAULT 0 NOT NULL,
    last_inbound_text text,
    last_outbound_text text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ops_attendance_commercial_valid CHECK ((commercial_stage = ANY (ARRAY['NONE'::text, 'QUOTE'::text, 'ORDER_CANDIDATE'::text, 'ORDER_CREATED'::text, 'COMPLETED'::text, 'CANCELLED'::text]))),
    CONSTRAINT ops_attendance_phone_format CHECK (((phone_e164 IS NULL) OR (phone_e164 ~ '^\+[0-9]{8,20}$'::text))),
    CONSTRAINT ops_attendance_reaction_valid CHECK (((last_reaction IS NULL) OR (last_reaction = ANY (ARRAY['THANKS'::text, 'ACK_WAIT'::text, 'FOLLOW_UP'::text, 'NEW_QUERY'::text, 'OTHER'::text])))),
    CONSTRAINT ops_attendance_state_valid CHECK ((current_state = ANY (ARRAY['NORMAL'::text, 'PENDING_HUMAN'::text, 'AWAITING_DATA'::text, 'QUOTE_RESPONDED'::text, 'CLOSING'::text, 'CLOSED'::text]))),
    CONSTRAINT ops_attendance_status_valid CHECK ((status = ANY (ARRAY['OPEN'::text, 'CLOSED'::text])))
);


--
-- Name: attendances_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.attendances_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: attendances_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.attendances_id_seq OWNED BY ops.attendances.id;


--
-- Name: audit_log; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.audit_log (
    id bigint NOT NULL,
    actor text,
    action text NOT NULL,
    entity_type text NOT NULL,
    entity_id text,
    old_value jsonb,
    new_value jsonb,
    metadata jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: audit_log_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.audit_log_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: audit_log_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.audit_log_id_seq OWNED BY ops.audit_log.id;


--
-- Name: bot_ai_providers; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.bot_ai_providers (
    id bigint NOT NULL,
    name text NOT NULL,
    provider_kind text DEFAULT 'CUSTOM'::text NOT NULL,
    endpoint_url text NOT NULL,
    model_name text DEFAULT ''::text NOT NULL,
    notes text DEFAULT ''::text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    is_default boolean DEFAULT false NOT NULL,
    created_by text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    auth_mode text DEFAULT 'none'::text NOT NULL,
    auth_header text DEFAULT 'Authorization'::text NOT NULL,
    secret_ref text DEFAULT ''::text NOT NULL,
    username text DEFAULT ''::text NOT NULL,
    password_ref text DEFAULT ''::text NOT NULL,
    CONSTRAINT bot_ai_providers_auth_mode_check CHECK ((auth_mode = ANY (ARRAY['none'::text, 'api_key'::text, 'bearer'::text, 'basic'::text]))),
    CONSTRAINT bot_ai_providers_provider_kind_check CHECK ((provider_kind = ANY (ARRAY['LOCAL'::text, 'CLOUD'::text, 'CUSTOM'::text])))
);


--
-- Name: bot_ai_providers_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.bot_ai_providers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bot_ai_providers_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.bot_ai_providers_id_seq OWNED BY ops.bot_ai_providers.id;


--
-- Name: bot_association_types; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.bot_association_types (
    id bigint NOT NULL,
    code text NOT NULL,
    label text NOT NULL,
    description text DEFAULT ''::text NOT NULL,
    value_type text DEFAULT 'TEXT'::text NOT NULL,
    value_source text,
    allows_synonyms boolean DEFAULT true NOT NULL,
    requires_catalog boolean DEFAULT false NOT NULL,
    requires_confirmation boolean DEFAULT false NOT NULL,
    essential boolean DEFAULT false NOT NULL,
    active boolean DEFAULT true NOT NULL,
    sort_order integer DEFAULT 100 NOT NULL,
    created_by text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT bot_association_types_value_type_check CHECK ((value_type = ANY (ARRAY['TEXT'::text, 'LIST'::text, 'CATALOG'::text])))
);


--
-- Name: bot_association_types_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.bot_association_types_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bot_association_types_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.bot_association_types_id_seq OWNED BY ops.bot_association_types.id;


--
-- Name: bot_behavior_rules; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.bot_behavior_rules (
    id bigint NOT NULL,
    category text NOT NULL,
    intent text NOT NULL,
    triggers text[] NOT NULL,
    response text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    priority integer DEFAULT 100 NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    created_by text DEFAULT 'system'::text NOT NULL,
    updated_by text DEFAULT 'system'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_bot_behavior_rules_category CHECK ((category = ANY (ARRAY['Sinônimo'::text, 'Gatilho de pedido'::text, 'Fechamento'::text, 'Saudação'::text, 'Fallback'::text, 'Resposta comportamental'::text]))),
    CONSTRAINT ck_bot_behavior_rules_triggers CHECK ((cardinality(triggers) > 0))
);


--
-- Name: bot_behavior_rules_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.bot_behavior_rules_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bot_behavior_rules_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.bot_behavior_rules_id_seq OWNED BY ops.bot_behavior_rules.id;


--
-- Name: bot_dictionary_releases; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.bot_dictionary_releases (
    id bigint NOT NULL,
    version bigint NOT NULL,
    status text NOT NULL,
    notes text,
    created_by text NOT NULL,
    approved_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    published_at timestamp with time zone,
    CONSTRAINT bot_dictionary_releases_status_check CHECK ((status = ANY (ARRAY['DRAFT'::text, 'PUBLISHED'::text, 'RETIRED'::text])))
);


--
-- Name: bot_dictionary_releases_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.bot_dictionary_releases_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bot_dictionary_releases_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.bot_dictionary_releases_id_seq OWNED BY ops.bot_dictionary_releases.id;


--
-- Name: bot_dictionary_terms; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.bot_dictionary_terms (
    id bigint NOT NULL,
    release_id bigint NOT NULL,
    kind text NOT NULL,
    canonical_value text NOT NULL,
    variant_value text NOT NULL,
    priority integer DEFAULT 100 NOT NULL,
    active boolean DEFAULT true NOT NULL,
    source_case_id bigint,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_by text DEFAULT 'system-migration'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: bot_dictionary_terms_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.bot_dictionary_terms_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bot_dictionary_terms_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.bot_dictionary_terms_id_seq OWNED BY ops.bot_dictionary_terms.id;


--
-- Name: bot_fallback_state; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.bot_fallback_state (
    session text NOT NULL,
    chat_id text NOT NULL,
    active boolean DEFAULT false NOT NULL,
    activated_at timestamp with time zone,
    cleared_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: bot_human_pauses; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.bot_human_pauses (
    session text NOT NULL,
    chat_id text NOT NULL,
    paused_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL
);


--
-- Name: bot_ignored_terms; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.bot_ignored_terms (
    id bigint NOT NULL,
    term text NOT NULL,
    normalized_term text NOT NULL,
    reason text DEFAULT ''::text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_by text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: bot_ignored_terms_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.bot_ignored_terms_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bot_ignored_terms_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.bot_ignored_terms_id_seq OWNED BY ops.bot_ignored_terms.id;


--
-- Name: bot_interpretation_events; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.bot_interpretation_events (
    id bigint NOT NULL,
    store_id text NOT NULL,
    channel_id text NOT NULL,
    session text NOT NULL,
    chat_id text NOT NULL,
    message_id text,
    attendance_id bigint,
    dictionary_release bigint,
    intent text,
    product_type text,
    brand text,
    model text,
    confidence numeric(5,4) DEFAULT 0 NOT NULL,
    resolution_status text NOT NULL,
    details jsonb DEFAULT '{}'::jsonb NOT NULL,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: bot_interpretation_events_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.bot_interpretation_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bot_interpretation_events_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.bot_interpretation_events_id_seq OWNED BY ops.bot_interpretation_events.id;


--
-- Name: bot_learning_cases; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.bot_learning_cases (
    id bigint NOT NULL,
    store_id text DEFAULT 'atual-pecas'::text NOT NULL,
    fingerprint text NOT NULL,
    sample_session text NOT NULL,
    sample_chat_id text NOT NULL,
    sample_message_id text,
    sample_original_text text NOT NULL,
    normalized_text text NOT NULL,
    detected_intent text,
    detected_product_type text,
    detected_brand text,
    detected_model text,
    confidence numeric(5,4) DEFAULT 0 NOT NULL,
    unresolved_reason text,
    occurrence_count bigint DEFAULT 1 NOT NULL,
    first_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    status text DEFAULT 'OPEN'::text NOT NULL,
    resolution jsonb,
    reviewed_by text,
    reviewed_at timestamp with time zone,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT bot_learning_cases_status_check CHECK ((status = ANY (ARRAY['OPEN'::text, 'REVIEWING'::text, 'RESOLVED'::text, 'IGNORED'::text])))
);


--
-- Name: bot_learning_cases_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.bot_learning_cases_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bot_learning_cases_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.bot_learning_cases_id_seq OWNED BY ops.bot_learning_cases.id;


--
-- Name: bot_learning_settings; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.bot_learning_settings (
    singleton boolean DEFAULT true NOT NULL,
    auto_collect_enabled boolean DEFAULT false NOT NULL,
    updated_by text DEFAULT 'migration'::text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    exibir_modelos_lista boolean DEFAULT false NOT NULL,
    CONSTRAINT bot_learning_settings_singleton_check CHECK (singleton)
);


--
-- Name: bot_order_quarantine; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.bot_order_quarantine (
    id bigint NOT NULL,
    session_id text NOT NULL,
    channel_id text NOT NULL,
    chat_id text NOT NULL,
    customer_phone text,
    status text DEFAULT 'quarantine'::text NOT NULL,
    items jsonb DEFAULT '[]'::jsonb NOT NULL,
    evidence jsonb DEFAULT '[]'::jsonb NOT NULL,
    signals jsonb DEFAULT '[]'::jsonb NOT NULL,
    confidence smallint,
    source_message_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    human_note text,
    reviewed_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    fingerprint text,
    CONSTRAINT bot_order_quarantine_confidence_check CHECK (((confidence IS NULL) OR ((confidence >= 0) AND (confidence <= 100)))),
    CONSTRAINT bot_order_quarantine_status_check CHECK ((status = ANY (ARRAY['quarantine'::text, 'pending'::text, 'awaiting_pickup'::text, 'finished'::text, 'cancelled'::text])))
);


--
-- Name: bot_order_quarantine_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.bot_order_quarantine_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bot_order_quarantine_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.bot_order_quarantine_id_seq OWNED BY ops.bot_order_quarantine.id;


--
-- Name: chat_controls; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.chat_controls (
    session text NOT NULL,
    chat_id text NOT NULL,
    mode text DEFAULT 'BOT'::text NOT NULL,
    assigned_collaborator_id bigint,
    assigned_label text,
    updated_by text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ops_chat_control_mode_ck CHECK ((mode = ANY (ARRAY['BOT'::text, 'HUMAN'::text])))
);


--
-- Name: client_commercial_profiles; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.client_commercial_profiles (
    client_id bigint NOT NULL,
    email text,
    document text,
    cpf text,
    cnpj text,
    whatsapp text,
    address_zip text,
    address_street text,
    address_number text,
    address_complement text,
    address_neighborhood text,
    address_city text,
    address_state text,
    notes text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: client_identities; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.client_identities (
    id bigint NOT NULL,
    client_id bigint NOT NULL,
    session text NOT NULL,
    chat_id text NOT NULL,
    lid text,
    pn_chat_id text,
    phone_e164 text,
    saved_name text,
    push_name text,
    first_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    messages_received bigint DEFAULT 0 NOT NULL,
    last_message_preview text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ops_identity_phone_format CHECK (((phone_e164 IS NULL) OR (phone_e164 ~ '^\+[0-9]{8,20}$'::text)))
);


--
-- Name: client_identities_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.client_identities_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: client_identities_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.client_identities_id_seq OWNED BY ops.client_identities.id;


--
-- Name: clients; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.clients (
    id bigint NOT NULL,
    phone_e164 text,
    status text DEFAULT 'UNKNOWN'::text NOT NULL,
    auto_name text,
    registered_name text,
    business_name text,
    notes text,
    tags jsonb DEFAULT '[]'::jsonb NOT NULL,
    first_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    messages_received bigint DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ops_clients_phone_format CHECK (((phone_e164 IS NULL) OR (phone_e164 ~ '^\+[0-9]{8,20}$'::text))),
    CONSTRAINT ops_clients_status_valid CHECK ((status = ANY (ARRAY['UNKNOWN'::text, 'CUSTOMER'::text, 'INTERNAL'::text, 'IGNORED'::text])))
);


--
-- Name: clients_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.clients_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: clients_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.clients_id_seq OWNED BY ops.clients.id;


--
-- Name: collaborator_devices; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.collaborator_devices (
    device_id uuid NOT NULL,
    collaborator_id bigint NOT NULL,
    device_name text NOT NULL,
    user_agent text,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    revoked_at timestamp with time zone,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL
);


--
-- Name: collaborator_functions; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.collaborator_functions (
    collaborator_id bigint NOT NULL,
    function_key text NOT NULL,
    granted_by text,
    granted_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: collaborator_logins; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.collaborator_logins (
    collaborator_id bigint NOT NULL,
    username text NOT NULL,
    password_hash text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    last_login_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: collaborator_permissions; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.collaborator_permissions (
    collaborator_id bigint NOT NULL,
    permission_key text NOT NULL,
    allowed boolean DEFAULT true NOT NULL,
    scope jsonb DEFAULT '{}'::jsonb NOT NULL,
    granted_by text,
    granted_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: collaborator_presence; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.collaborator_presence (
    collaborator_id bigint NOT NULL,
    status text DEFAULT 'OFFLINE'::text NOT NULL,
    checked_in_at timestamp with time zone,
    checked_out_at timestamp with time zone,
    last_heartbeat_at timestamp with time zone,
    last_user_activity_at timestamp with time zone,
    status_changed_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ops_presence_status_ck CHECK ((status = ANY (ARRAY['AVAILABLE'::text, 'PAUSE'::text, 'LUNCH'::text, 'AWAY'::text, 'OFFLINE'::text])))
);


--
-- Name: collaborator_presence_events; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.collaborator_presence_events (
    id bigint NOT NULL,
    collaborator_id bigint NOT NULL,
    status text NOT NULL,
    actor text,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT ops_presence_event_status_ck CHECK ((status = ANY (ARRAY['AVAILABLE'::text, 'PAUSE'::text, 'LUNCH'::text, 'AWAY'::text, 'OFFLINE'::text])))
);


--
-- Name: collaborator_presence_events_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.collaborator_presence_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: collaborator_presence_events_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.collaborator_presence_events_id_seq OWNED BY ops.collaborator_presence_events.id;


--
-- Name: collaborator_sessions; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.collaborator_sessions (
    collaborator_id bigint NOT NULL,
    session text NOT NULL,
    granted_by text,
    granted_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ops_collaborator_session_valid CHECK ((session = ANY (ARRAY['atual'::text, 'atual-02'::text, 'atual-03'::text])))
);


--
-- Name: device_pair_tokens; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.device_pair_tokens (
    id bigint NOT NULL,
    token_hash text NOT NULL,
    collaborator_id bigint NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    consumed_at timestamp with time zone,
    created_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: device_pair_tokens_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.device_pair_tokens_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: device_pair_tokens_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.device_pair_tokens_id_seq OWNED BY ops.device_pair_tokens.id;


--
-- Name: function_definitions; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.function_definitions (
    function_key text NOT NULL,
    title text NOT NULL,
    description text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    sort_order integer DEFAULT 100 NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: function_permissions; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.function_permissions (
    function_key text NOT NULL,
    permission_key text NOT NULL
);


--
-- Name: group_settings; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.group_settings (
    setting_key text NOT NULL,
    setting_value jsonb NOT NULL,
    description text NOT NULL,
    updated_by text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: help_catalog; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.help_catalog (
    help_key text NOT NULL,
    title text NOT NULL,
    short_text text NOT NULL,
    details_text text NOT NULL,
    warning_text text,
    audience text DEFAULT 'ALL'::text NOT NULL,
    page_route text,
    sort_order integer DEFAULT 100 NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ops_help_catalog_audience_valid CHECK ((audience = ANY (ARRAY['ALL'::text, 'ADMIN'::text, 'OPERATIONAL'::text])))
);


--
-- Name: help_pending_events; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.help_pending_events (
    id bigint NOT NULL,
    pending_id bigint NOT NULL,
    event_type text NOT NULL,
    actor text NOT NULL,
    event_text text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: help_pending_events_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.help_pending_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: help_pending_events_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.help_pending_events_id_seq OWNED BY ops.help_pending_events.id;


--
-- Name: help_pendings_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.help_pendings_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: help_pendings_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.help_pendings_id_seq OWNED BY ops.help_pendings.id;


--
-- Name: help_settings; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.help_settings (
    setting_key text NOT NULL,
    setting_value jsonb NOT NULL,
    description text NOT NULL,
    updated_by text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: human_bridge_dedup; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.human_bridge_dedup (
    source_key text NOT NULL,
    pending_id bigint,
    event_kind text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: identity_event_dedup; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.identity_event_dedup (
    event_key text NOT NULL,
    captured_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: internal_numbers; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.internal_numbers (
    id bigint NOT NULL,
    phone_e164 text,
    display_name text NOT NULL,
    role_name text,
    enabled boolean DEFAULT true NOT NULL,
    notes text,
    created_by text,
    updated_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    role_code text,
    password_hash text,
    password_updated_at timestamp with time zone,
    last_login_at timestamp with time zone,
    work_mode text DEFAULT 'PRESENTIAL'::text NOT NULL,
    username text,
    home_preference text DEFAULT 'AUTO'::text,
    CONSTRAINT ops_internal_home_preference_ck CHECK ((home_preference = ANY (ARRAY['AUTO'::text, 'PDV'::text, 'ATTENDANCE'::text]))),
    CONSTRAINT ops_internal_phone_format CHECK ((phone_e164 ~ '^\+[0-9]{8,20}$'::text)),
    CONSTRAINT ops_internal_role_code_valid CHECK (((role_code IS NULL) OR (role_code = ANY (ARRAY['ADMIN'::text, 'SUPERVISOR'::text, 'ATENDENTE'::text, 'EXPEDICAO'::text, 'PDV'::text, 'GERENTE'::text])))),
    CONSTRAINT ops_internal_work_mode_ck CHECK ((work_mode = ANY (ARRAY['PRESENTIAL'::text, 'REMOTE'::text, 'HYBRID'::text])))
);


--
-- Name: internal_numbers_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.internal_numbers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: internal_numbers_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.internal_numbers_id_seq OWNED BY ops.internal_numbers.id;


--
-- Name: internal_settings; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.internal_settings (
    setting_key text NOT NULL,
    setting_value jsonb NOT NULL,
    description text NOT NULL,
    updated_by text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: module_registry; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.module_registry (
    module_key text NOT NULL,
    title text NOT NULL,
    route text NOT NULL,
    description text NOT NULL,
    phase_number integer NOT NULL,
    status text DEFAULT 'PLANNED'::text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    sort_order integer DEFAULT 100 NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    release_state text DEFAULT 'STABLE'::text NOT NULL,
    product_line text,
    CONSTRAINT module_status_valid CHECK ((status = ANY (ARRAY['FOUNDATION'::text, 'PLANNED'::text, 'IN_PROGRESS'::text, 'ACTIVE'::text, 'DISABLED'::text]))),
    CONSTRAINT ops_module_registry_release_state_ck CHECK ((release_state = ANY (ARRAY['STABLE'::text, 'BETA'::text, 'EXPERIMENTAL'::text])))
);


--
-- Name: operational_groups; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.operational_groups (
    id bigint NOT NULL,
    purpose_code text NOT NULL,
    display_name text NOT NULL,
    group_chat_id text NOT NULL,
    sending_session text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    is_primary boolean DEFAULT false NOT NULL,
    priority integer DEFAULT 100 NOT NULL,
    notes text,
    created_by text,
    updated_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ops_group_chat_id_valid CHECK ((group_chat_id ~ '^[0-9A-Za-z._:-]+@g\.us$'::text)),
    CONSTRAINT ops_group_priority_valid CHECK (((priority >= 1) AND (priority <= 10000))),
    CONSTRAINT ops_group_purpose_valid CHECK ((purpose_code = ANY (ARRAY['HELP'::text, 'ORDERS'::text, 'ALERTS'::text, 'SUPERVISION'::text, 'CUSTOM'::text]))),
    CONSTRAINT ops_group_session_valid CHECK ((sending_session = ANY (ARRAY['atual'::text, 'atual-02'::text, 'atual-03'::text])))
);


--
-- Name: operational_groups_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.operational_groups_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: operational_groups_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.operational_groups_id_seq OWNED BY ops.operational_groups.id;


--
-- Name: permission_definitions; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.permission_definitions (
    permission_key text NOT NULL,
    group_key text NOT NULL,
    title text NOT NULL,
    description text NOT NULL,
    sensitive boolean DEFAULT false NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    sort_order integer DEFAULT 100 NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: platform_users; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.platform_users (
    id bigint NOT NULL,
    username text NOT NULL,
    display_name text NOT NULL,
    role_code text NOT NULL,
    password_hash text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    last_login_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ops_platform_users_role_ck CHECK ((role_code = 'OWNER'::text))
);


--
-- Name: platform_users_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.platform_users_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: platform_users_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.platform_users_id_seq OWNED BY ops.platform_users.id;


--
-- Name: product_lines; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.product_lines (
    line_key text NOT NULL,
    title text NOT NULL,
    description text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    sort_order integer DEFAULT 100 NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: schema_version; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.schema_version (
    id bigint NOT NULL,
    version text NOT NULL,
    phase text NOT NULL,
    description text NOT NULL,
    applied_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: schema_version_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.schema_version_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: schema_version_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.schema_version_id_seq OWNED BY ops.schema_version.id;


--
-- Name: settings; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.settings (
    setting_key text NOT NULL,
    setting_value jsonb NOT NULL,
    description text NOT NULL,
    updated_by text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: user_preferences; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.user_preferences (
    principal_key text NOT NULL,
    preference_key text NOT NULL,
    preference_value jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: v_attendances_summary; Type: VIEW; Schema: ops; Owner: -
--

CREATE VIEW ops.v_attendances_summary AS
 SELECT a.id,
    a.client_id,
    a.phone_e164,
    a.session,
    a.status,
    a.current_state,
    a.last_reaction,
    a.commercial_stage,
    a.started_at,
    a.last_activity_at,
    a.pending_since,
    a.inbound_count,
    a.outbound_count,
    a.fallback_count,
    a.last_inbound_text,
    a.last_outbound_text,
    COALESCE(c.registered_name, c.business_name, c.auto_name, 'Sem nome'::text) AS client_name
   FROM (ops.attendances a
     LEFT JOIN ops.clients c ON ((c.id = a.client_id)));


--
-- Name: v_clients_summary; Type: VIEW; Schema: ops; Owner: -
--

CREATE VIEW ops.v_clients_summary AS
SELECT
    NULL::bigint AS id,
    NULL::text AS status,
    NULL::text AS phone_e164,
    NULL::text AS display_name,
    NULL::text AS registered_name,
    NULL::text AS business_name,
    NULL::text AS auto_name,
    NULL::text AS notes,
    NULL::timestamp with time zone AS first_seen_at,
    NULL::timestamp with time zone AS last_seen_at,
    NULL::bigint AS messages_received,
    NULL::text AS sessions,
    NULL::text AS whatsapp_saved_name,
    NULL::text AS whatsapp_push_name;


--
-- Name: workstation_sessions; Type: TABLE; Schema: ops; Owner: -
--

CREATE TABLE ops.workstation_sessions (
    id bigint NOT NULL,
    workstation_id text NOT NULL,
    collaborator_id bigint NOT NULL,
    token_hash text NOT NULL,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    ended_at timestamp with time zone,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL
);


--
-- Name: workstation_sessions_id_seq; Type: SEQUENCE; Schema: ops; Owner: -
--

CREATE SEQUENCE ops.workstation_sessions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: workstation_sessions_id_seq; Type: SEQUENCE OWNED BY; Schema: ops; Owner: -
--

ALTER SEQUENCE ops.workstation_sessions_id_seq OWNED BY ops.workstation_sessions.id;


--
-- Name: app_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.app_settings (
    chave text NOT NULL,
    valor text NOT NULL,
    descricao text,
    atualizado_em timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: attribute_definitions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.attribute_definitions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    chave text NOT NULL,
    nome text NOT NULL,
    categoria_id uuid,
    opcoes text[] DEFAULT '{}'::text[] NOT NULL,
    ativo boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: audit_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.audit_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    event_type text NOT NULL,
    entity_type text,
    entity_id uuid,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: bak_bateria_apple_names_20261128; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_bateria_apple_names_20261128 (
    id uuid,
    product_code text,
    name text
);


--
-- Name: bak_device_model_aliases_dup_20261128; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_device_model_aliases_dup_20261128 (
    device_model_id uuid,
    alias text,
    normalized_alias text,
    created_at timestamp with time zone
);


--
-- Name: bak_device_models_dup_20261128; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_device_models_dup_20261128 (
    id uuid,
    brand_id uuid,
    name text,
    normalized_name text,
    active boolean,
    created_at timestamp with time zone,
    network_generation text
);


--
-- Name: bak_ipad_names_20261128; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_ipad_names_20261128 (
    id uuid,
    product_code text,
    name text
);


--
-- Name: bak_kg50_metadata_20261128; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_kg50_metadata_20261128 (
    id uuid,
    product_code text,
    name text,
    metadata jsonb
);


--
-- Name: bak_model_norm_inv_dup_20261128; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_model_norm_inv_dup_20261128 (
    inventory_key text,
    manufacturer text,
    public_brand_name text,
    commercial_model text,
    manufacturer_key text,
    model_lookup_key text,
    normalized_public_model_name text,
    model_lookup_occurrences integer,
    technical_model_codes text,
    source_model_status text,
    battery_codes text,
    battery_code_classification text,
    battery_code_validation text,
    battery_overall_status text,
    battery_shared_groups text,
    battery_compatible_models text,
    screen_shared_groups text,
    screen_items text,
    screen_compatible_models text,
    local_sources text,
    evidence_urls text,
    observations text,
    network_generation text,
    network_status text,
    public_device_model_id uuid,
    device_registry_model_id uuid,
    dataset_version text,
    batch_id uuid,
    imported_at timestamp with time zone
);


--
-- Name: bak_palavras_coladas_modelos_20261128; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_palavras_coladas_modelos_20261128 (
    id uuid,
    name text
);


--
-- Name: bak_palavras_coladas_produtos_20261128; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_palavras_coladas_produtos_20261128 (
    id uuid,
    product_code text,
    name text
);


--
-- Name: bak_product_categories_tags_20261127; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_product_categories_tags_20261127 (
    id uuid,
    name text,
    normalization_tags text[]
);


--
-- Name: bak_product_device_models_dup_20261128; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_product_device_models_dup_20261128 (
    product_id uuid,
    device_model_id uuid
);


--
-- Name: bak_product_names_dup_20261128; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_product_names_dup_20261128 (
    id uuid,
    product_code text,
    name text
);


--
-- Name: bak_s21fe_tags_20261127; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_s21fe_tags_20261127 (
    id uuid,
    name text,
    metadata jsonb
);


--
-- Name: bak_snapshot_names_dup_20261128; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bak_snapshot_names_dup_20261128 (
    id uuid,
    product_name_snapshot text
);


--
-- Name: bot_catalog_visibility_rules; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bot_catalog_visibility_rules (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    dimension text NOT NULL,
    ref_id uuid NOT NULL,
    mode text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    descricao text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT bot_catalog_visibility_rules_dimension_check CHECK ((dimension = ANY (ARRAY['supplier'::text, 'category'::text, 'brand'::text, 'quality'::text, 'manufacturer'::text, 'product'::text]))),
    CONSTRAINT bot_catalog_visibility_rules_mode_check CHECK ((mode = ANY (ARRAY['include'::text, 'exclude'::text])))
);


--
-- Name: bot_fallback_audit; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bot_fallback_audit (
    id bigint NOT NULL,
    session text,
    telefone text,
    gatilho text,
    mensagem text,
    occurred_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: bot_fallback_audit_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.bot_fallback_audit_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bot_fallback_audit_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.bot_fallback_audit_id_seq OWNED BY public.bot_fallback_audit.id;


--
-- Name: bot_keyword_rules; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bot_keyword_rules (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tipo text NOT NULL,
    chaves text[] NOT NULL,
    resposta text NOT NULL,
    match_mode text DEFAULT 'exato'::text NOT NULL,
    prioridade integer DEFAULT 100 NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    descricao text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT bot_keyword_rules_match_mode_check CHECK ((match_mode = ANY (ARRAY['exato'::text, 'contem'::text]))),
    CONSTRAINT bot_keyword_rules_tipo_check CHECK ((tipo = ANY (ARRAY['reacao'::text, 'agradecimento'::text])))
);


--
-- Name: bot_order_message_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bot_order_message_events (
    session text NOT NULL,
    message_id text NOT NULL,
    request_fingerprint text NOT NULL,
    outcome jsonb NOT NULL,
    order_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT bot_order_message_events_message_id_check CHECK (((length(btrim(message_id)) >= 1) AND (length(btrim(message_id)) <= 255))),
    CONSTRAINT bot_order_message_events_request_fingerprint_check CHECK ((request_fingerprint ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT bot_order_message_events_session_check CHECK (((length(btrim(session)) >= 1) AND (length(btrim(session)) <= 120)))
);


--
-- Name: bot_product_aliases; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.bot_product_aliases (
    id bigint NOT NULL,
    product_id uuid NOT NULL,
    alias text NOT NULL,
    normalized_alias text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: bot_product_aliases_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.bot_product_aliases_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: bot_product_aliases_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.bot_product_aliases_id_seq OWNED BY public.bot_product_aliases.id;


--
-- Name: cases; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.cases (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    code text,
    title text NOT NULL,
    contact_id uuid,
    status text DEFAULT 'aberto'::text NOT NULL,
    current_stage text,
    due_date date,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: catalogo_sync_auditoria_20261203_18; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.catalogo_sync_auditoria_20261203_18 (
    product_id uuid NOT NULL,
    product_code text NOT NULL,
    other_code text NOT NULL,
    source_cell text NOT NULL,
    expected_name text NOT NULL,
    expected_category text NOT NULL,
    expected_brand text NOT NULL,
    previous_price numeric NOT NULL,
    target_price numeric NOT NULL,
    previous_label text NOT NULL,
    target_label text NOT NULL,
    expected_stock numeric NOT NULL,
    previous_updated_at timestamp with time zone,
    applied_updated_at timestamp with time zone
);


--
-- Name: catalogo_sync_auditoria_20261203_23; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.catalogo_sync_auditoria_20261203_23 (
    product_id uuid NOT NULL,
    product_code text NOT NULL,
    other_code text,
    source_cell text NOT NULL,
    expected_name text NOT NULL,
    expected_category text NOT NULL,
    expected_brand text NOT NULL,
    previous_price numeric NOT NULL,
    target_price numeric NOT NULL,
    previous_label text NOT NULL,
    target_label text NOT NULL,
    expected_stock numeric NOT NULL,
    previous_updated_at timestamp with time zone,
    applied_updated_at timestamp with time zone
);


--
-- Name: catalogo_sync_auditoria_20261203_52; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.catalogo_sync_auditoria_20261203_52 (
    product_id uuid NOT NULL,
    product_code text NOT NULL,
    source_cell text NOT NULL,
    expected_name text NOT NULL,
    expected_category text NOT NULL,
    expected_brand text NOT NULL,
    expected_price numeric NOT NULL,
    previous_label text NOT NULL,
    target_label text NOT NULL,
    expected_stock numeric NOT NULL,
    previous_updated_at timestamp with time zone,
    applied_updated_at timestamp with time zone
);


--
-- Name: catalogo_sync_auditoria_20261203_iphone13_vivid; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.catalogo_sync_auditoria_20261203_iphone13_vivid (
    product_id uuid NOT NULL,
    product_code text NOT NULL,
    source_cell text NOT NULL,
    product_name text NOT NULL,
    category_id uuid NOT NULL,
    expected_price numeric NOT NULL,
    expected_stock numeric NOT NULL,
    expected_active boolean NOT NULL,
    previous_label text NOT NULL,
    target_label text NOT NULL,
    previous_updated_at timestamp with time zone,
    applied_updated_at timestamp with time zone
);


--
-- Name: compat_backup_created_device_models_20261124; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.compat_backup_created_device_models_20261124 (
    id uuid NOT NULL,
    name text,
    brand_id uuid,
    normalized_name text
);


--
-- Name: compat_backup_created_links_20261124; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.compat_backup_created_links_20261124 (
    product_id uuid NOT NULL,
    device_model_id uuid NOT NULL
);


--
-- Name: configuracoes_notificacoes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.configuracoes_notificacoes (
    chave text NOT NULL,
    nome text NOT NULL,
    tipo_destino text DEFAULT 'numero'::text NOT NULL,
    destino text,
    ativo boolean DEFAULT false NOT NULL,
    atualizado_em timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT configuracoes_notificacoes_tipo_destino_check CHECK ((tipo_destino = ANY (ARRAY['numero'::text, 'grupo'::text])))
);


--
-- Name: contact_aliases; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.contact_aliases (
    id bigint NOT NULL,
    contact_id uuid NOT NULL,
    kind text NOT NULL,
    value text NOT NULL,
    normalized text NOT NULL,
    source text DEFAULT 'wa4'::text NOT NULL,
    created_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT contact_aliases_kind_check CHECK ((kind = ANY (ARRAY['nome'::text, 'comercial'::text, 'telefone'::text])))
);


--
-- Name: contact_aliases_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.contact_aliases_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: contact_aliases_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.contact_aliases_id_seq OWNED BY public.contact_aliases.id;


--
-- Name: contacts_customer_code_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.contacts_customer_code_seq
    START WITH 100001
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: contacts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.contacts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    phone text,
    email text,
    contact_type text DEFAULT 'cliente'::text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    commercial_name text,
    address text,
    customer_code bigint DEFAULT nextval('public.contacts_customer_code_seq'::regclass),
    CONSTRAINT contacts_customer_code_required_for_customer CHECK (((contact_type <> 'cliente'::text) OR (customer_code IS NOT NULL)))
);


--
-- Name: customer_credit_entries; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_credit_entries (
    id bigint NOT NULL,
    customer_id uuid NOT NULL,
    kind text NOT NULL,
    amount numeric(14,2) NOT NULL,
    balance_after numeric(14,2) NOT NULL,
    return_id uuid,
    order_id uuid,
    request_id uuid,
    consent text,
    actor text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT customer_credit_entries_amount_check CHECK ((amount > (0)::numeric)),
    CONSTRAINT customer_credit_entries_balance_after_check CHECK ((balance_after >= (0)::numeric)),
    CONSTRAINT customer_credit_entries_check CHECK ((((kind = 'credito'::text) AND (return_id IS NOT NULL) AND (order_id IS NOT NULL) AND (request_id IS NULL) AND (length(btrim(COALESCE(consent, ''::text))) > 0)) OR ((kind = 'compra'::text) AND (return_id IS NULL) AND (order_id IS NOT NULL) AND (request_id IS NULL) AND (consent IS NULL)) OR ((kind = 'retirada'::text) AND (return_id IS NULL) AND (order_id IS NULL) AND (request_id IS NOT NULL) AND (consent IS NULL)))),
    CONSTRAINT customer_credit_entries_kind_check CHECK ((kind = ANY (ARRAY['credito'::text, 'compra'::text, 'retirada'::text])))
);


--
-- Name: customer_credit_entries_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.customer_credit_entries ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.customer_credit_entries_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: customer_order_checkouts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_order_checkouts (
    order_id uuid NOT NULL,
    pickup_method text NOT NULL,
    recipient_name text NOT NULL,
    pickup_notes text,
    payment_method text NOT NULL,
    total_paid numeric(14,2) NOT NULL,
    cash_received numeric(14,2),
    cash_change numeric(14,2),
    confirmed_at timestamp with time zone DEFAULT now() NOT NULL,
    credit_used numeric(14,2) DEFAULT 0 NOT NULL,
    credit_notice_at timestamp with time zone,
    credit_notice_by text,
    wa4_queue_id bigint,
    CONSTRAINT customer_order_checkouts_pickup_method_check CHECK ((pickup_method = ANY (ARRAY['cliente'::text, 'terceiro'::text, 'uber'::text, 'motoboy'::text, 'taxi'::text, 'outro'::text]))),
    CONSTRAINT customer_order_checkouts_recipient_name_check CHECK ((length(btrim(recipient_name)) > 0)),
    CONSTRAINT customer_order_checkouts_total_paid_check CHECK ((total_paid >= (0)::numeric)),
    CONSTRAINT wa4_customer_order_checkouts_check CHECK ((((credit_used >= (0)::numeric) AND (credit_used <= total_paid) AND (((payment_method = 'pix'::text) AND (cash_received IS NULL) AND (cash_change IS NULL)) OR ((payment_method = 'dinheiro'::text) AND (cash_received IS NOT NULL) AND (cash_change IS NOT NULL) AND (cash_received >= (total_paid - credit_used)) AND (cash_change = (cash_received - (total_paid - credit_used)))) OR ((payment_method = 'credito'::text) AND (credit_used > (0)::numeric) AND (credit_used = total_paid) AND (cash_received IS NULL) AND (cash_change IS NULL)))) OR ((payment_method = 'nao_informado'::text) AND (wa4_queue_id IS NOT NULL) AND (total_paid > (0)::numeric) AND (credit_used = (0)::numeric) AND (cash_received IS NULL) AND (cash_change IS NULL)))),
    CONSTRAINT wa4_customer_order_checkouts_payment_method_check CHECK (((payment_method = ANY (ARRAY['pix'::text, 'dinheiro'::text, 'credito'::text])) OR ((payment_method = 'nao_informado'::text) AND (wa4_queue_id IS NOT NULL) AND (total_paid > (0)::numeric) AND (credit_used = (0)::numeric) AND (cash_received IS NULL) AND (cash_change IS NULL))))
);


--
-- Name: customer_order_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_order_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    order_id uuid NOT NULL,
    event_type text NOT NULL,
    old_status text,
    new_status text,
    description text,
    created_by text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: customer_order_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_order_items (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    order_id uuid NOT NULL,
    product_id uuid,
    product_name_snapshot text NOT NULL,
    sku_snapshot text,
    quantity numeric(14,3) NOT NULL,
    unit_snapshot text DEFAULT 'unidade'::text NOT NULL,
    unit_price_snapshot numeric(14,2),
    status text DEFAULT 'solicitado'::text NOT NULL,
    product_attributes jsonb DEFAULT '{}'::jsonb NOT NULL,
    notes text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    unit_price_paid_snapshot numeric(14,2),
    delivered_at timestamp with time zone,
    supplier_id uuid,
    supplier_name_snapshot text,
    unit_cost_reference_snapshot numeric(14,2),
    CONSTRAINT customer_order_items_product_name_snapshot_check CHECK ((length(btrim(product_name_snapshot)) > 0)),
    CONSTRAINT customer_order_items_quantity_check CHECK ((quantity > (0)::numeric)),
    CONSTRAINT customer_order_items_status_check CHECK ((status = ANY (ARRAY['solicitado'::text, 'reservado'::text, 'separando'::text, 'pronto'::text, 'entregue'::text, 'indisponivel'::text, 'cancelado'::text]))),
    CONSTRAINT customer_order_items_unit_cost_reference_snapshot_check CHECK (((unit_cost_reference_snapshot IS NULL) OR (unit_cost_reference_snapshot >= (0)::numeric))),
    CONSTRAINT customer_order_items_unit_price_paid_snapshot_check CHECK (((unit_price_paid_snapshot IS NULL) OR (unit_price_paid_snapshot >= (0)::numeric))),
    CONSTRAINT customer_order_items_unit_price_snapshot_check CHECK (((unit_price_snapshot IS NULL) OR (unit_price_snapshot >= (0)::numeric)))
);


--
-- Name: customer_order_number_ledger; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_order_number_ledger (
    order_number bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT customer_order_number_ledger_order_number_check CHECK (((order_number >= 10000) AND (order_number <= 99999)))
);


--
-- Name: customer_order_number_reservations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_order_number_reservations (
    request_idempotency_key uuid NOT NULL,
    customer_id uuid NOT NULL,
    order_number bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    used_at timestamp with time zone
);


--
-- Name: customer_order_sellers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_order_sellers (
    order_id uuid NOT NULL,
    seller_id uuid NOT NULL,
    seller_name_snapshot text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: customer_order_stock_reservations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_order_stock_reservations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    order_id uuid NOT NULL,
    order_item_id uuid NOT NULL,
    product_id uuid NOT NULL,
    quantity numeric(14,3) NOT NULL,
    status text DEFAULT 'active'::text NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    released_at timestamp with time zone,
    consumed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT customer_order_stock_reservations_check CHECK (((status = 'consumed'::text) = (consumed_at IS NOT NULL))),
    CONSTRAINT customer_order_stock_reservations_check1 CHECK (((status = 'active'::text) OR (released_at IS NOT NULL) OR (consumed_at IS NOT NULL))),
    CONSTRAINT customer_order_stock_reservations_quantity_check CHECK ((quantity > (0)::numeric)),
    CONSTRAINT customer_order_stock_reservations_status_check CHECK ((status = ANY (ARRAY['active'::text, 'released'::text, 'expired'::text, 'consumed'::text])))
);


--
-- Name: customer_orders; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_orders (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    order_number bigint DEFAULT public.next_customer_order_number_5digits() NOT NULL,
    customer_id uuid NOT NULL,
    customer_name_snapshot text NOT NULL,
    customer_phone_snapshot text NOT NULL,
    status text DEFAULT 'solicitado'::text NOT NULL,
    source text DEFAULT 'painel'::text NOT NULL,
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    needed_by timestamp with time zone,
    notes text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    customer_commercial_name_snapshot text,
    delivered_at timestamp with time zone,
    reservation_status text DEFAULT 'none'::text NOT NULL,
    reservation_expires_at timestamp with time zone,
    request_idempotency_key uuid,
    sale_origin text,
    CONSTRAINT customer_orders_check CHECK (((needed_by IS NULL) OR (needed_by >= requested_at))),
    CONSTRAINT customer_orders_customer_name_snapshot_check CHECK ((length(btrim(customer_name_snapshot)) > 0)),
    CONSTRAINT customer_orders_customer_phone_snapshot_check CHECK ((length(btrim(customer_phone_snapshot)) > 0)),
    CONSTRAINT customer_orders_reservation_status_ck CHECK ((reservation_status = ANY (ARRAY['none'::text, 'active'::text, 'partial'::text, 'released'::text, 'expired'::text, 'consumed'::text]))),
    CONSTRAINT customer_orders_sale_origin_check CHECK (((sale_origin IS NULL) OR (sale_origin = ANY (ARRAY['presencial'::text, 'whatsapp'::text])))),
    CONSTRAINT customer_orders_source_check CHECK ((source = ANY (ARRAY['painel'::text, 'whatsapp'::text, 'bot'::text, 'balcao'::text, 'outro'::text]))),
    CONSTRAINT customer_orders_status_check CHECK ((status = ANY (ARRAY['rascunho'::text, 'solicitado'::text, 'confirmado'::text, 'separando'::text, 'pronto'::text, 'entregue'::text, 'cancelado'::text])))
);


--
-- Name: customer_return_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_return_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    return_id uuid NOT NULL,
    event_type text NOT NULL,
    description text NOT NULL,
    created_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT customer_return_events_description_check CHECK ((length(btrim(description)) > 0))
);


--
-- Name: customer_return_refund_vouchers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_return_refund_vouchers (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    voucher_number bigint NOT NULL,
    return_id uuid NOT NULL,
    status text NOT NULL,
    base_amount numeric(14,2) NOT NULL,
    adjustment_amount numeric(14,2) DEFAULT 0 NOT NULL,
    adjustment_reason text,
    final_amount numeric(14,2) NOT NULL,
    requires_manager_approval boolean DEFAULT false NOT NULL,
    issued_by text,
    issued_at timestamp with time zone DEFAULT now() NOT NULL,
    authorized_by text,
    authorized_at timestamp with time zone,
    printed_by text,
    printed_at timestamp with time zone,
    paid_by text,
    paid_at timestamp with time zone,
    payment_note text,
    voided_by text,
    voided_at timestamp with time zone,
    void_reason text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone DEFAULT ((date_trunc('day'::text, (now() AT TIME ZONE 'America/Sao_Paulo'::text)) + '1 day'::interval) AT TIME ZONE 'America/Sao_Paulo'::text) NOT NULL,
    CONSTRAINT customer_return_refund_vouchers_base_amount_check CHECK ((base_amount > (0)::numeric)),
    CONSTRAINT customer_return_refund_vouchers_check CHECK (((adjustment_amount = (0)::numeric) OR ((adjustment_reason IS NOT NULL) AND (length(btrim(adjustment_reason)) > 0)))),
    CONSTRAINT customer_return_refund_vouchers_check1 CHECK (((status <> 'pago'::text) OR (paid_at IS NOT NULL))),
    CONSTRAINT customer_return_refund_vouchers_check2 CHECK (((status <> 'cancelado'::text) OR ((voided_at IS NOT NULL) AND (length(btrim(COALESCE(void_reason, ''::text))) > 0)))),
    CONSTRAINT customer_return_refund_vouchers_final_amount_check CHECK ((final_amount > (0)::numeric)),
    CONSTRAINT customer_return_refund_vouchers_status_check CHECK ((status = ANY (ARRAY['pendente_autorizacao'::text, 'emitido'::text, 'pago'::text, 'cancelado'::text, 'expirado'::text])))
);


--
-- Name: customer_return_refund_vouchers_voucher_number_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.customer_return_refund_vouchers ALTER COLUMN voucher_number ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.customer_return_refund_vouchers_voucher_number_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: customer_return_sellers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_return_sellers (
    return_id uuid NOT NULL,
    seller_id uuid NOT NULL,
    seller_name_snapshot text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: customer_returns; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_returns (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    return_number bigint NOT NULL,
    return_type text NOT NULL,
    status text DEFAULT 'registrada'::text NOT NULL,
    customer_id uuid NOT NULL,
    customer_name_snapshot text NOT NULL,
    customer_phone_snapshot text NOT NULL,
    customer_commercial_name_snapshot text,
    order_id uuid NOT NULL,
    order_item_id uuid NOT NULL,
    order_number_snapshot bigint NOT NULL,
    purchased_at_snapshot timestamp with time zone,
    product_id uuid,
    product_name_snapshot text NOT NULL,
    sku_snapshot text,
    quantity numeric(14,3) NOT NULL,
    unit_snapshot text DEFAULT 'unidade'::text NOT NULL,
    unit_price_paid_snapshot numeric(14,2) NOT NULL,
    current_unit_price_snapshot numeric(14,2),
    replacement_product_id uuid,
    replacement_product_name_snapshot text,
    replacement_unit_price_snapshot numeric(14,2),
    screen_film_required boolean DEFAULT false NOT NULL,
    screen_film_returned boolean,
    film_product_id uuid,
    film_name_snapshot text,
    film_charge_snapshot numeric(14,2) DEFAULT 0 NOT NULL,
    financial_difference_snapshot numeric(14,2) NOT NULL,
    reason text NOT NULL,
    resolution text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    warranty_id uuid,
    warranty_number_snapshot bigint,
    warranty_expires_at_snapshot timestamp with time zone,
    triage_checks jsonb DEFAULT '{}'::jsonb NOT NULL,
    triage_completed_at timestamp with time zone,
    stock_effect_applied_at timestamp with time zone,
    stock_effect_by text,
    stock_effect_snapshot jsonb DEFAULT '{}'::jsonb NOT NULL,
    exchange_resolution text DEFAULT 'cash_refund'::text NOT NULL,
    exchange_supplier_id uuid,
    exchange_supplier_name_snapshot text,
    credit_request_id uuid,
    credit_request_digest text,
    difference_payment_method text,
    difference_payment_confirmed_at timestamp with time zone,
    difference_payment_confirmed_by text,
    CONSTRAINT customer_returns_check CHECK (((screen_film_required AND (screen_film_returned IS NOT NULL) AND (screen_film_returned OR (film_charge_snapshot > (0)::numeric))) OR ((NOT screen_film_required) AND (screen_film_returned IS NULL) AND (film_charge_snapshot = (0)::numeric)))),
    CONSTRAINT customer_returns_check1 CHECK ((((return_type = 'devolucao'::text) AND (replacement_product_id IS NULL) AND (replacement_product_name_snapshot IS NULL)) OR ((return_type = 'troca'::text) AND (replacement_product_name_snapshot IS NOT NULL)))),
    CONSTRAINT customer_returns_current_unit_price_snapshot_check CHECK (((current_unit_price_snapshot IS NULL) OR (current_unit_price_snapshot >= (0)::numeric))),
    CONSTRAINT customer_returns_customer_name_snapshot_check CHECK ((length(btrim(customer_name_snapshot)) > 0)),
    CONSTRAINT customer_returns_difference_payment_check CHECK ((((difference_payment_method IS NULL) AND (difference_payment_confirmed_at IS NULL) AND (difference_payment_confirmed_by IS NULL)) OR ((return_type = 'troca'::text) AND (financial_difference_snapshot > (0)::numeric) AND (difference_payment_method = ANY (ARRAY['pix'::text, 'dinheiro'::text, 'cartao'::text])) AND (difference_payment_confirmed_at IS NOT NULL) AND (length(btrim(COALESCE(difference_payment_confirmed_by, ''::text))) > 0)))),
    CONSTRAINT customer_returns_exchange_resolution_check CHECK ((exchange_resolution = ANY (ARRAY['cash_refund'::text, 'same_product'::text, 'other_product_legacy'::text, 'different_product_credit'::text]))),
    CONSTRAINT customer_returns_film_charge_snapshot_check CHECK ((film_charge_snapshot >= (0)::numeric)),
    CONSTRAINT customer_returns_product_name_snapshot_check CHECK ((length(btrim(product_name_snapshot)) > 0)),
    CONSTRAINT customer_returns_quantity_check CHECK ((quantity > (0)::numeric)),
    CONSTRAINT customer_returns_reason_check CHECK ((length(btrim(reason)) > 0)),
    CONSTRAINT customer_returns_replacement_unit_price_snapshot_check CHECK (((replacement_unit_price_snapshot IS NULL) OR (replacement_unit_price_snapshot >= (0)::numeric))),
    CONSTRAINT customer_returns_return_type_check CHECK ((return_type = ANY (ARRAY['devolucao'::text, 'troca'::text]))),
    CONSTRAINT customer_returns_status_check CHECK ((status = ANY (ARRAY['registrada'::text, 'em_analise'::text, 'aprovada'::text, 'recusada'::text, 'concluida'::text, 'cancelada'::text]))),
    CONSTRAINT customer_returns_unit_price_paid_snapshot_check CHECK ((unit_price_paid_snapshot >= (0)::numeric))
);


--
-- Name: customer_returns_return_number_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.customer_returns ALTER COLUMN return_number ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.customer_returns_return_number_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: device_model_aliases; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.device_model_aliases (
    device_model_id uuid NOT NULL,
    alias text NOT NULL,
    normalized_alias text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT device_model_aliases_alias_check CHECK ((btrim(alias) <> ''::text)),
    CONSTRAINT device_model_aliases_normalized_alias_check CHECK ((btrim(normalized_alias) <> ''::text))
);


--
-- Name: interactions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.interactions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    contact_id uuid,
    case_id uuid,
    channel text DEFAULT 'manual'::text NOT NULL,
    direction text DEFAULT 'inbound'::text NOT NULL,
    message text NOT NULL,
    classification text,
    status text DEFAULT 'registered'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: intervencoes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.intervencoes (
    id bigint NOT NULL,
    chat_id text NOT NULL,
    mensagem text NOT NULL,
    motivo text,
    status text DEFAULT 'aguardando_humano'::text NOT NULL,
    criado_em timestamp with time zone DEFAULT now() NOT NULL,
    resolvido_em timestamp with time zone
);


--
-- Name: intervencoes_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.intervencoes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: intervencoes_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.intervencoes_id_seq OWNED BY public.intervencoes.id;


--
-- Name: minimum_stock_rule_assignments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.minimum_stock_rule_assignments (
    product_id uuid NOT NULL,
    rule_id uuid,
    last_applied numeric(14,3) NOT NULL,
    CONSTRAINT minimum_stock_rule_assignments_last_applied_check CHECK ((last_applied >= (0)::numeric))
);


--
-- Name: minimum_stock_rules; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.minimum_stock_rules (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    category_id uuid NOT NULL,
    supplier_id uuid,
    device_brand_id uuid,
    part_manufacturer_id uuid,
    quality_level_id uuid,
    minimum_stock numeric(14,3) NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT minimum_stock_rules_minimum_stock_check CHECK ((minimum_stock > (0)::numeric))
);


--
-- Name: order_catalog_category_brand_exclusions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.order_catalog_category_brand_exclusions (
    category_id uuid NOT NULL,
    brand_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: order_catalog_category_brand_policies; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.order_catalog_category_brand_policies (
    category_id uuid NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: order_catalog_category_visibility_overrides; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.order_catalog_category_visibility_overrides (
    category_id uuid NOT NULL,
    is_visible boolean NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: order_reservation_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.order_reservation_settings (
    singleton boolean DEFAULT true NOT NULL,
    enabled boolean DEFAULT false NOT NULL,
    expiration_days integer DEFAULT 5 NOT NULL,
    updated_by text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    catalog_category_ids uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    catalog_brand_ids uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    catalog_category_selection_enabled boolean DEFAULT false NOT NULL,
    CONSTRAINT order_reservation_settings_expiration_days_check CHECK (((expiration_days >= 1) AND (expiration_days <= 30))),
    CONSTRAINT order_reservation_settings_singleton_check CHECK (singleton)
);


--
-- Name: panel_access_levels; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_access_levels (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    login_mode text NOT NULL,
    description text,
    is_system boolean DEFAULT false NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT panel_access_levels_login_mode_check CHECK ((login_mode = ANY (ARRAY['admin'::text, 'seller'::text, 'mobile_stock'::text, 'combined'::text, 'delegated_admin'::text]))),
    CONSTRAINT panel_access_levels_name_check CHECK (((length(btrim(name)) >= 2) AND (length(btrim(name)) <= 100)))
);


--
-- Name: panel_access_permissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_access_permissions (
    access_level_id uuid NOT NULL,
    permission_key text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT panel_access_permissions_permission_key_check CHECK ((permission_key ~ '^[a-z]+:[a-z.]+$'::text))
);


--
-- Name: panel_auto_refresh_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_auto_refresh_settings (
    singleton boolean DEFAULT true NOT NULL,
    interval_seconds integer DEFAULT 60 NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text,
    CONSTRAINT panel_auto_refresh_settings_interval_seconds_check CHECK ((interval_seconds = ANY (ARRAY[0, 15, 30, 60, 120, 300]))),
    CONSTRAINT panel_auto_refresh_settings_singleton_check CHECK (singleton)
);


--
-- Name: panel_catalog_authority; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_catalog_authority (
    singleton boolean DEFAULT true NOT NULL,
    source text DEFAULT 'sheets'::text NOT NULL,
    changed_at timestamp with time zone DEFAULT now() NOT NULL,
    reason text DEFAULT 'Initial state'::text NOT NULL,
    CONSTRAINT panel_catalog_authority_singleton_check CHECK (singleton),
    CONSTRAINT panel_catalog_authority_source_check CHECK ((source = ANY (ARRAY['sheets'::text, 'database'::text])))
);


--
-- Name: panel_catalog_source_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_catalog_source_settings (
    singleton boolean DEFAULT true NOT NULL,
    requested_source text DEFAULT 'sheets'::text NOT NULL,
    last_preflight_status text DEFAULT 'not_run'::text NOT NULL,
    last_preflight_at timestamp with time zone,
    last_preflight_summary jsonb DEFAULT '{}'::jsonb NOT NULL,
    applied_at timestamp with time zone DEFAULT now() NOT NULL,
    applied_by text,
    panel_preflight_status text DEFAULT 'not_run'::text NOT NULL,
    panel_preflight_at timestamp with time zone,
    panel_preflight_summary jsonb DEFAULT '{}'::jsonb NOT NULL,
    cutover_enabled boolean DEFAULT false NOT NULL,
    CONSTRAINT panel_catalog_source_settings_last_preflight_status_check CHECK ((last_preflight_status = ANY (ARRAY['not_run'::text, 'passed'::text, 'failed'::text, 'unavailable'::text]))),
    CONSTRAINT panel_catalog_source_settings_panel_preflight_status_check CHECK ((panel_preflight_status = ANY (ARRAY['not_run'::text, 'passed'::text, 'failed'::text, 'unavailable'::text]))),
    CONSTRAINT panel_catalog_source_settings_requested_source_check CHECK ((requested_source = ANY (ARRAY['sheets'::text, 'database'::text, 'both'::text]))),
    CONSTRAINT panel_catalog_source_settings_singleton_check CHECK (singleton)
);


--
-- Name: panel_collaborator_profiles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_collaborator_profiles (
    user_id uuid NOT NULL,
    notes text DEFAULT ''::text NOT NULL,
    archived_at timestamp with time zone,
    deleted_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT panel_collaborator_profiles_check CHECK (((archived_at IS NULL) OR (deleted_at IS NULL)))
);


--
-- Name: panel_finance_attempts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_finance_attempts (
    principal_digest text NOT NULL,
    failure_count integer DEFAULT 0 NOT NULL,
    last_failure timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: panel_finance_security; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_finance_security (
    singleton boolean DEFAULT true NOT NULL,
    password_hash text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT panel_finance_security_singleton_check CHECK (singleton)
);


--
-- Name: panel_finance_unlocks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_finance_unlocks (
    token_digest text NOT NULL,
    principal_digest text NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: panel_finance_users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_finance_users (
    user_id uuid NOT NULL,
    granted_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: panel_owner_equivalences; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_owner_equivalences (
    user_id uuid NOT NULL,
    granted_at timestamp with time zone DEFAULT now() NOT NULL,
    granted_by text NOT NULL,
    revoked_at timestamp with time zone,
    revoked_by text
);


--
-- Name: panel_physical_inventory_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_physical_inventory_settings (
    singleton boolean DEFAULT true NOT NULL,
    mobile_requires_approval boolean DEFAULT true NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text,
    CONSTRAINT panel_physical_inventory_settings_singleton_check CHECK (singleton)
);


--
-- Name: panel_return_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_return_settings (
    singleton boolean DEFAULT true NOT NULL,
    refund_requires_manager_approval boolean DEFAULT false NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text,
    screen_film_charge_default numeric(14,2) DEFAULT 0 NOT NULL,
    CONSTRAINT panel_return_settings_screen_film_charge_default_check CHECK ((screen_film_charge_default >= (0)::numeric)),
    CONSTRAINT panel_return_settings_singleton_check CHECK (singleton)
);


--
-- Name: panel_sessions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_sessions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    token_digest character(64) NOT NULL,
    csrf_digest character(64) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    revoked_at timestamp with time zone,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: panel_statistics_attempts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_statistics_attempts (
    principal_digest text NOT NULL,
    failure_count integer DEFAULT 0 NOT NULL,
    last_failure timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: panel_statistics_security; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_statistics_security (
    singleton boolean DEFAULT true NOT NULL,
    password_hash text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    protection_enabled boolean DEFAULT false NOT NULL,
    CONSTRAINT panel_statistics_security_singleton_check CHECK (singleton)
);


--
-- Name: panel_statistics_unlocks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_statistics_unlocks (
    token_digest text NOT NULL,
    principal_digest text NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: panel_user_permissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_user_permissions (
    user_id uuid NOT NULL,
    permission_key text NOT NULL,
    enabled boolean NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT panel_user_permissions_permission_key_check CHECK ((permission_key ~ '^[a-z]+:[a-z.]+$'::text))
);


--
-- Name: panel_user_temporary_permissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_user_temporary_permissions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    permissions text[] NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    granted_at timestamp with time zone DEFAULT now() NOT NULL,
    granted_by uuid,
    CONSTRAINT panel_user_temporary_permissions_permissions_check CHECK ((cardinality(permissions) > 0))
);


--
-- Name: panel_users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.panel_users (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    username text NOT NULL,
    display_name text NOT NULL,
    password_hash text NOT NULL,
    access_level_id uuid NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT panel_users_display_name_check CHECK (((length(btrim(display_name)) >= 2) AND (length(btrim(display_name)) <= 160))),
    CONSTRAINT panel_users_username_check CHECK (((length(btrim(username)) >= 3) AND (length(btrim(username)) <= 80)))
);


--
-- Name: pdm_unificado_v4_before_20261124; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.pdm_unificado_v4_before_20261124 (
    product_id uuid,
    device_model_id uuid
);


--
-- Name: physical_inventory_scans; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.physical_inventory_scans (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    session_id uuid NOT NULL,
    product_id uuid NOT NULL,
    identifier_id uuid,
    identifier_type text NOT NULL,
    code_value text NOT NULL,
    quantity numeric(14,3) NOT NULL,
    packaging_note text,
    scanned_by text,
    scanned_at timestamp with time zone DEFAULT now() NOT NULL,
    scanned_by_user_id uuid,
    CONSTRAINT physical_inventory_scans_identifier_type_check CHECK ((identifier_type = ANY (ARRAY['barcode'::text, 'qr_code'::text]))),
    CONSTRAINT physical_inventory_scans_quantity_check CHECK ((quantity > (0)::numeric))
);


--
-- Name: physical_inventory_session_code_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.physical_inventory_session_code_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: physical_inventory_session_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.physical_inventory_session_items (
    session_id uuid NOT NULL,
    product_id uuid NOT NULL,
    product_snapshot jsonb NOT NULL,
    expected_quantity numeric(14,3) DEFAULT 0 NOT NULL,
    counted_quantity numeric(14,3),
    counted_at timestamp with time zone,
    counted_by text,
    count_note text,
    counted_by_user_id uuid,
    counted_by_authenticated boolean DEFAULT false NOT NULL,
    CONSTRAINT physical_inventory_session_items_counted_quantity_check CHECK (((counted_quantity IS NULL) OR (counted_quantity >= (0)::numeric))),
    CONSTRAINT physical_inventory_session_items_expected_quantity_check CHECK ((expected_quantity >= (0)::numeric))
);


--
-- Name: physical_inventory_sessions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.physical_inventory_sessions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    session_code text DEFAULT ('INV-'::text || lpad((nextval('public.physical_inventory_session_code_seq'::regclass))::text, 8, '0'::text)) NOT NULL,
    title text,
    status text DEFAULT 'open'::text NOT NULL,
    responsible text NOT NULL,
    scheduled_for date DEFAULT CURRENT_DATE NOT NULL,
    scope jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    cancelled_at timestamp with time zone,
    reviewed_at timestamp with time zone,
    reviewed_by text,
    review_note text,
    requires_approval boolean DEFAULT true NOT NULL,
    CONSTRAINT physical_inventory_sessions_responsible_check CHECK (((length(btrim(responsible)) >= 2) AND (length(btrim(responsible)) <= 180))),
    CONSTRAINT physical_inventory_sessions_status_check CHECK ((status = ANY (ARRAY['open'::text, 'pending_review'::text, 'approved'::text, 'rejected'::text, 'completed'::text, 'cancelled'::text])))
);


--
-- Name: print_agent_expired_keys; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.print_agent_expired_keys (
    digest bytea NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: print_agent_print_logs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.print_agent_print_logs (
    id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    source_key text,
    event_type text NOT NULL,
    event_label text,
    status text,
    queue_id bigint,
    order_id uuid,
    order_number bigint,
    order_status text,
    customer_id uuid,
    customer_name text,
    customer_phone text,
    customer_found boolean DEFAULT false NOT NULL,
    operator_acted boolean DEFAULT false NOT NULL,
    operator_updated boolean DEFAULT false NOT NULL,
    printed boolean DEFAULT false NOT NULL,
    actor text,
    device_id text,
    station_label text,
    printer_name text,
    printer_port text,
    printer_kind text,
    printer_host text,
    print_mode text,
    printer_hardware_id text,
    agent_version text,
    copies integer,
    job_id bigint,
    channel text,
    sale_origin text,
    message_id text,
    sender text,
    total_items integer,
    total_amount numeric(12,2),
    duration_ms integer,
    details jsonb DEFAULT '{}'::jsonb NOT NULL
);


--
-- Name: print_agent_print_logs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.print_agent_print_logs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: print_agent_print_logs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.print_agent_print_logs_id_seq OWNED BY public.print_agent_print_logs.id;


--
-- Name: print_agent_printer_lease; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.print_agent_printer_lease (
    singleton boolean DEFAULT true NOT NULL,
    designated_device_id text,
    designated_owner_label text,
    designated_at timestamp with time zone,
    designated_by text,
    device_id text,
    owner_label text,
    token_hash text,
    acquired_at timestamp with time zone,
    lease_until timestamp with time zone,
    CONSTRAINT print_agent_printer_lease_check CHECK (((device_id IS NULL) = (token_hash IS NULL))),
    CONSTRAINT print_agent_printer_lease_check1 CHECK (((designated_device_id IS NULL) = (designated_owner_label IS NULL))),
    CONSTRAINT print_agent_printer_lease_singleton_check CHECK (singleton)
);


--
-- Name: print_agent_queue; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.print_agent_queue (
    id bigint NOT NULL,
    message_id text,
    sender text,
    message_text text,
    suggested_order_number bigint,
    order_id uuid,
    sale_origin text,
    linked_by text,
    issued_by text,
    issued_at timestamp with time zone,
    payload_snapshot jsonb,
    copies integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    message_occurred_at timestamp with time zone,
    wa4_intake boolean,
    wa4_review text,
    wa4_key_hash bytea,
    CONSTRAINT print_agent_queue_check1 CHECK (((issued_at IS NULL) OR ((order_id IS NOT NULL) AND (copies IS NOT NULL)))),
    CONSTRAINT print_agent_queue_check2 CHECK (((wa4_review IS NULL) OR ((order_id IS NULL) AND (message_id IS NOT NULL) AND (btrim(wa4_review) <> ''::text)))),
    CONSTRAINT print_agent_queue_copies_check CHECK ((copies = ANY (ARRAY[1, 2]))),
    CONSTRAINT print_agent_queue_sale_origin_check CHECK ((sale_origin = ANY (ARRAY['presencial'::text, 'whatsapp'::text]))),
    CONSTRAINT print_agent_queue_wa4_key_hash_check CHECK ((octet_length(wa4_key_hash) = 32)),
    CONSTRAINT wa4_origin_pending CHECK ((((order_id IS NULL) = (sale_origin IS NULL)) OR ((order_id IS NOT NULL) AND (sale_origin IS NULL) AND (wa4_intake IS TRUE) AND (wa4_key_hash IS NOT NULL) AND (message_id IS NOT NULL))))
);


--
-- Name: print_agent_queue_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.print_agent_queue_events (
    id bigint NOT NULL,
    queue_id bigint,
    order_id uuid,
    event_type text NOT NULL,
    actor text DEFAULT 'Operador'::text NOT NULL,
    device_id text,
    copies integer,
    details jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT print_agent_queue_events_copies_check CHECK ((copies = ANY (ARRAY[1, 2]))),
    CONSTRAINT wa4_events CHECK (((event_type = ANY (ARRAY['printer_designated'::text, 'printer_reassigned'::text, 'printer_claimed'::text, 'printer_renewed'::text, 'printer_released'::text, 'order_linked'::text, 'coupon_prepared'::text, 'coupon_reprinted'::text, 'coupon_print_authorized'::text, 'print_dialog_closed'::text, 'message_content_redacted'::text, 'queue_expired'::text])) OR ((event_type = 'wa4_review'::text) AND (queue_id IS NOT NULL))))
);


--
-- Name: print_agent_queue_events_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.print_agent_queue_events ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.print_agent_queue_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: print_agent_queue_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.print_agent_queue ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.print_agent_queue_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: print_agent_receiver_sync_state; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.print_agent_receiver_sync_state (
    sender text NOT NULL,
    last_timestamp bigint NOT NULL,
    scan_since bigint,
    scan_until bigint,
    scan_offset integer DEFAULT 0 NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT print_agent_receiver_sync_state_last_timestamp_check CHECK ((last_timestamp >= 0)),
    CONSTRAINT print_agent_receiver_sync_state_scan_offset_check CHECK ((scan_offset >= 0))
);


--
-- Name: print_agent_storage_samples; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.print_agent_storage_samples (
    sample_date date NOT NULL,
    database_bytes bigint NOT NULL,
    print_queue_bytes bigint NOT NULL,
    queue_rows bigint NOT NULL,
    message_bodies bigint NOT NULL,
    measured_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT print_agent_storage_samples_database_bytes_check CHECK ((database_bytes >= 0)),
    CONSTRAINT print_agent_storage_samples_message_bodies_check CHECK ((message_bodies >= 0)),
    CONSTRAINT print_agent_storage_samples_print_queue_bytes_check CHECK ((print_queue_bytes >= 0)),
    CONSTRAINT print_agent_storage_samples_queue_rows_check CHECK ((queue_rows >= 0))
);


--
-- Name: product_category_links; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.product_category_links (
    product_id uuid NOT NULL,
    category_id uuid NOT NULL
);


--
-- Name: product_identifiers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.product_identifiers (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    product_id uuid NOT NULL,
    identifier_type text NOT NULL,
    code_value text NOT NULL,
    normalized_value text NOT NULL,
    packaging_note text,
    created_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT product_identifiers_code_value_check CHECK (((length(btrim(code_value)) >= 1) AND (length(btrim(code_value)) <= 500))),
    CONSTRAINT product_identifiers_identifier_type_check CHECK ((identifier_type = ANY (ARRAY['barcode'::text, 'qr_code'::text])))
);


--
-- Name: product_management_profiles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.product_management_profiles (
    product_id uuid NOT NULL,
    category_id uuid,
    category_override boolean DEFAULT false NOT NULL,
    brand_id uuid,
    brand_override boolean DEFAULT false NOT NULL,
    manufacturer_id uuid,
    manufacturer_override boolean DEFAULT false NOT NULL,
    quality_level_id uuid,
    quality_override boolean DEFAULT false NOT NULL,
    frame_type text,
    frame_type_override boolean DEFAULT false NOT NULL,
    compatibility_notes text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT product_management_profiles_frame_type_check CHECK (((frame_type IS NULL) OR (frame_type = ANY (ARRAY['com_aro'::text, 'sem_aro'::text, 'nao_aplica'::text]))))
);


--
-- Name: product_photos; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.product_photos (
    product_id uuid NOT NULL,
    image_bytes bytea NOT NULL,
    byte_size integer NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT product_photos_byte_size_check CHECK (((byte_size >= 1) AND (byte_size <= 98304))),
    CONSTRAINT product_photos_check CHECK ((octet_length(image_bytes) = byte_size))
);


--
-- Name: product_relations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.product_relations (
    product_id uuid NOT NULL,
    related_product_id uuid NOT NULL,
    relation_type text DEFAULT 'similar'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT product_relations_check CHECK ((product_id < related_product_id)),
    CONSTRAINT product_relations_relation_type_check CHECK ((relation_type = ANY (ARRAY['same_specification'::text, 'variant'::text, 'similar'::text])))
);


--
-- Name: product_sources; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.product_sources (
    source_name text NOT NULL,
    external_key text NOT NULL,
    product_id uuid NOT NULL,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: product_suppliers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.product_suppliers (
    product_id uuid NOT NULL,
    supplier_id uuid NOT NULL,
    supplier_sku text,
    purchase_cost numeric(14,2),
    is_primary boolean DEFAULT false NOT NULL,
    notes text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT product_suppliers_purchase_cost_check CHECK (((purchase_cost IS NULL) OR (purchase_cost >= (0)::numeric)))
);


--
-- Name: products_audit_bak_20261127; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.products_audit_bak_20261127 (
    id uuid,
    sku text,
    name text,
    description text,
    category_id uuid,
    brand_id uuid,
    manufacturer_id uuid,
    quality_level_id uuid,
    unit text,
    cost numeric(14,2),
    price numeric(14,2),
    stock_quantity numeric(14,3),
    minimum_stock numeric(14,3),
    active boolean,
    metadata jsonb,
    created_at timestamp with time zone,
    updated_at timestamp with time zone,
    frame_type text,
    availability_label text,
    product_code text,
    barcode text,
    stock_counted_at timestamp with time zone,
    commercial_name text,
    supplier_code text,
    manufacturer_code text
);


--
-- Name: products_availability_before_20261124; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.products_availability_before_20261124 (
    id uuid,
    availability_label text,
    updated_at timestamp with time zone
);


--
-- Name: products_bak_20261127; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.products_bak_20261127 (
    id uuid,
    sku text,
    name text,
    description text,
    category_id uuid,
    brand_id uuid,
    manufacturer_id uuid,
    quality_level_id uuid,
    unit text,
    cost numeric(14,2),
    price numeric(14,2),
    stock_quantity numeric(14,3),
    minimum_stock numeric(14,3),
    active boolean,
    metadata jsonb,
    created_at timestamp with time zone,
    updated_at timestamp with time zone,
    frame_type text,
    availability_label text,
    product_code text,
    barcode text,
    stock_counted_at timestamp with time zone,
    commercial_name text,
    supplier_code text,
    manufacturer_code text
);


--
-- Name: products_brand_before_20261124; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.products_brand_before_20261124 (
    id uuid,
    brand_id uuid
);


--
-- Name: produtos_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.produtos_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: produtos_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.produtos_id_seq OWNED BY public.produtos.id;


--
-- Name: promotional_programs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.promotional_programs (
    id integer NOT NULL,
    program_number integer NOT NULL,
    title text DEFAULT ''::text,
    message_text text DEFAULT ''::text,
    image_url text DEFAULT ''::text,
    active boolean DEFAULT false,
    start_date timestamp with time zone,
    end_date timestamp with time zone,
    send_when text DEFAULT 'first_contact'::text NOT NULL,
    repeat_every_days integer DEFAULT 1,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    send_after_time time without time zone DEFAULT '08:30:00'::time without time zone,
    send_before_time time without time zone,
    image_base64 text,
    image_content_type text,
    CONSTRAINT promotional_programs_program_number_check CHECK (((program_number >= 1) AND (program_number <= 5)))
);


--
-- Name: promotional_programs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.promotional_programs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: promotional_programs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.promotional_programs_id_seq OWNED BY public.promotional_programs.id;


--
-- Name: promotional_sent_log; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.promotional_sent_log (
    id integer NOT NULL,
    program_id integer,
    client_phone text NOT NULL,
    sent_at timestamp with time zone DEFAULT now(),
    period text,
    session text
);


--
-- Name: promotional_sent_log_backup_20261231; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.promotional_sent_log_backup_20261231 (
    id integer,
    program_id integer,
    client_phone text,
    sent_at timestamp with time zone,
    period text
);


--
-- Name: promotional_sent_log_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.promotional_sent_log_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: promotional_sent_log_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.promotional_sent_log_id_seq OWNED BY public.promotional_sent_log.id;


--
-- Name: quality_suppliers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.quality_suppliers (
    quality_id uuid NOT NULL,
    supplier_id uuid NOT NULL,
    is_default boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: replenishment_document_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.replenishment_document_items (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    document_id uuid NOT NULL,
    product_id uuid,
    exchange_queue_id uuid,
    product_code text,
    product_name text NOT NULL,
    unit text NOT NULL,
    supplier_name text,
    minimum_stock numeric(14,3),
    available_stock numeric(14,3),
    planned_quantity numeric(14,3) NOT NULL,
    gross_requirement numeric(14,3),
    CONSTRAINT replenishment_document_items_check CHECK (((gross_requirement IS NULL) OR (gross_requirement >= planned_quantity))),
    CONSTRAINT replenishment_document_items_check1 CHECK (((exchange_queue_id IS NULL) OR (planned_quantity > (0)::numeric))),
    CONSTRAINT replenishment_document_items_planned_quantity_check CHECK ((planned_quantity >= (0)::numeric))
);


--
-- Name: replenishment_documents; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.replenishment_documents (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    document_number bigint NOT NULL,
    kind text NOT NULL,
    code text GENERATED ALWAYS AS ((
CASE kind
    WHEN 'shopping'::text THEN 'LC-'::text
    ELSE 'LT-'::text
END || (document_number)::text)) STORED,
    filters jsonb DEFAULT '{}'::jsonb NOT NULL,
    generated_by text NOT NULL,
    generation_key uuid,
    generation_hash text,
    generated_at timestamp with time zone DEFAULT now() NOT NULL,
    status text DEFAULT 'open'::text NOT NULL,
    completed_at timestamp with time zone,
    completed_by text,
    CONSTRAINT replenishment_documents_check CHECK (((generation_key IS NULL) = (generation_hash IS NULL))),
    CONSTRAINT replenishment_documents_check1 CHECK ((((status = 'open'::text) AND (completed_at IS NULL) AND (completed_by IS NULL)) OR ((status = 'completed'::text) AND (completed_at IS NOT NULL) AND (completed_by IS NOT NULL)))),
    CONSTRAINT replenishment_documents_kind_check CHECK ((kind = ANY (ARRAY['shopping'::text, 'exchange'::text]))),
    CONSTRAINT replenishment_documents_status_check CHECK ((status = ANY (ARRAY['open'::text, 'completed'::text])))
);


--
-- Name: replenishment_documents_document_number_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.replenishment_documents ALTER COLUMN document_number ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.replenishment_documents_document_number_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: replenishment_purchase_offsets; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.replenishment_purchase_offsets (
    purchase_item_id uuid NOT NULL,
    exchange_item_id uuid NOT NULL,
    selected_quantity numeric(14,3) NOT NULL,
    applied_quantity numeric(14,3) NOT NULL,
    CONSTRAINT replenishment_purchase_offsets_check CHECK (((applied_quantity >= (0)::numeric) AND (applied_quantity <= selected_quantity))),
    CONSTRAINT replenishment_purchase_offsets_selected_quantity_check CHECK ((selected_quantity >= (0)::numeric))
);


--
-- Name: replenishment_receipt_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.replenishment_receipt_items (
    document_item_id uuid NOT NULL,
    received_quantity numeric(14,3) NOT NULL,
    missing_quantity numeric(14,3) NOT NULL,
    note text DEFAULT ''::text NOT NULL,
    previous_stock numeric(14,3),
    new_stock numeric(14,3),
    recorded_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT replenishment_receipt_items_check CHECK (((missing_quantity = (0)::numeric) OR (length(btrim(note)) > 0))),
    CONSTRAINT replenishment_receipt_items_missing_quantity_check CHECK ((missing_quantity >= (0)::numeric)),
    CONSTRAINT replenishment_receipt_items_received_quantity_check CHECK ((received_quantity >= (0)::numeric))
);


--
-- Name: sales_quotes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sales_quotes (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    quote_number bigint NOT NULL,
    request_idempotency_key uuid NOT NULL,
    request_hash text NOT NULL,
    customer_id uuid NOT NULL,
    customer_name_snapshot text NOT NULL,
    customer_phone_snapshot text,
    seller_id uuid NOT NULL,
    seller_name_snapshot text NOT NULL,
    items jsonb NOT NULL,
    notes text,
    created_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: sales_quotes_quote_number_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.sales_quotes_quote_number_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: sales_quotes_quote_number_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.sales_quotes_quote_number_seq OWNED BY public.sales_quotes.quote_number;


--
-- Name: sales_staff; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sales_staff (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    display_name text NOT NULL,
    collaborator_id uuid,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: shopping_manual_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.shopping_manual_items (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    supplier_id uuid NOT NULL,
    product_id uuid NOT NULL,
    quantity_to_buy numeric NOT NULL,
    notes text,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT shopping_manual_items_quantity_to_buy_check CHECK ((quantity_to_buy > (0)::numeric))
);


--
-- Name: shopping_quantity_overrides; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.shopping_quantity_overrides (
    product_id uuid NOT NULL,
    quantity_to_buy numeric NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT shopping_quantity_overrides_quantity_to_buy_check CHECK ((quantity_to_buy > (0)::numeric))
);


--
-- Name: sincronizacoes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sincronizacoes (
    id bigint NOT NULL,
    origem character varying(50) DEFAULT 'google_sheets'::character varying NOT NULL,
    iniciado_em timestamp without time zone DEFAULT now() NOT NULL,
    finalizado_em timestamp without time zone,
    status character varying(30) DEFAULT 'iniciado'::character varying NOT NULL,
    produtos_lidos integer DEFAULT 0 NOT NULL,
    produtos_inseridos integer DEFAULT 0 NOT NULL,
    produtos_atualizados integer DEFAULT 0 NOT NULL,
    produtos_ignorados integer DEFAULT 0 NOT NULL,
    erros integer DEFAULT 0 NOT NULL,
    detalhes text
);


--
-- Name: sincronizacoes_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.sincronizacoes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: sincronizacoes_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.sincronizacoes_id_seq OWNED BY public.sincronizacoes.id;


--
-- Name: source_records; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.source_records (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    source_name text NOT NULL,
    entity_type text DEFAULT 'sheet_row'::text NOT NULL,
    external_key text,
    payload jsonb NOT NULL,
    source_updated_at timestamp with time zone,
    synced_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: supplier_exchange_queue; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.supplier_exchange_queue (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    queue_number bigint NOT NULL,
    return_id uuid NOT NULL,
    order_item_id uuid NOT NULL,
    customer_id uuid NOT NULL,
    supplier_id uuid,
    supplier_name_snapshot text NOT NULL,
    customer_name_snapshot text NOT NULL,
    customer_phone_snapshot text NOT NULL,
    order_number_snapshot bigint NOT NULL,
    product_name_snapshot text NOT NULL,
    quantity numeric(14,3) NOT NULL,
    defect_description text NOT NULL,
    status text DEFAULT 'aguardando_envio'::text NOT NULL,
    created_by text,
    sent_to_supplier_at timestamp with time zone,
    resolved_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT supplier_exchange_queue_customer_name_snapshot_check CHECK ((length(btrim(customer_name_snapshot)) > 0)),
    CONSTRAINT supplier_exchange_queue_defect_description_check CHECK ((length(btrim(defect_description)) >= 2)),
    CONSTRAINT supplier_exchange_queue_product_name_snapshot_check CHECK ((length(btrim(product_name_snapshot)) > 0)),
    CONSTRAINT supplier_exchange_queue_quantity_check CHECK ((quantity > (0)::numeric)),
    CONSTRAINT supplier_exchange_queue_status_check CHECK ((status = ANY (ARRAY['aguardando_envio'::text, 'enviada_fornecedor'::text, 'resolvida'::text, 'cancelada'::text]))),
    CONSTRAINT supplier_exchange_queue_supplier_name_snapshot_check CHECK ((length(btrim(supplier_name_snapshot)) > 0))
);


--
-- Name: supplier_exchange_queue_queue_number_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.supplier_exchange_queue ALTER COLUMN queue_number ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.supplier_exchange_queue_queue_number_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_screen_refund_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.supplier_screen_refund_items (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    list_id uuid NOT NULL,
    queue_id uuid NOT NULL,
    quantity numeric(14,3) NOT NULL,
    cost_per_unit numeric(14,2),
    cost_evidence text,
    inspection jsonb NOT NULL,
    defect_description text NOT NULL,
    CONSTRAINT supplier_screen_refund_items_check CHECK ((((cost_per_unit IS NULL) AND (cost_evidence IS NULL)) OR ((cost_per_unit IS NOT NULL) AND (length(btrim(cost_evidence)) >= 2)))),
    CONSTRAINT supplier_screen_refund_items_cost_per_unit_check CHECK ((cost_per_unit >= (0)::numeric)),
    CONSTRAINT supplier_screen_refund_items_defect_description_check CHECK ((length(btrim(defect_description)) >= 2)),
    CONSTRAINT supplier_screen_refund_items_quantity_check CHECK (((quantity > (0)::numeric) AND (quantity = trunc(quantity))))
);


--
-- Name: supplier_screen_refund_lists; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.supplier_screen_refund_lists (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    number bigint NOT NULL,
    code text GENERATED ALWAYS AS (('RF-'::text || (number)::text)) STORED,
    supplier_id uuid NOT NULL,
    request_id uuid NOT NULL,
    request_hash text NOT NULL,
    created_by text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    status text DEFAULT 'open'::text NOT NULL,
    settled_at timestamp with time zone,
    settled_by text,
    settlement_note text,
    settlement_shortfall numeric(14,2),
    CONSTRAINT supplier_screen_refund_lists_check CHECK ((((status = 'open'::text) AND (settled_at IS NULL) AND (settled_by IS NULL) AND (settlement_note IS NULL) AND (settlement_shortfall IS NULL)) OR ((status = 'settled'::text) AND (settled_at IS NOT NULL) AND (settled_by IS NOT NULL) AND (length(btrim(settled_by)) > 0) AND (settlement_shortfall IS NOT NULL) AND ((settlement_shortfall = (0)::numeric) OR ((settlement_note IS NOT NULL) AND (length(btrim(settlement_note)) >= 2)))))),
    CONSTRAINT supplier_screen_refund_lists_created_by_check CHECK ((length(btrim(created_by)) > 0)),
    CONSTRAINT supplier_screen_refund_lists_settlement_shortfall_check CHECK ((settlement_shortfall >= (0)::numeric)),
    CONSTRAINT supplier_screen_refund_lists_status_check CHECK ((status = ANY (ARRAY['open'::text, 'settled'::text])))
);


--
-- Name: supplier_screen_refund_lists_number_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.supplier_screen_refund_lists ALTER COLUMN number ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.supplier_screen_refund_lists_number_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_screen_refund_payments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.supplier_screen_refund_payments (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    list_id uuid NOT NULL,
    request_id uuid NOT NULL,
    amount numeric(14,2) NOT NULL,
    note text DEFAULT ''::text NOT NULL,
    received_by text NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT supplier_screen_refund_payments_amount_check CHECK ((amount > (0)::numeric)),
    CONSTRAINT supplier_screen_refund_payments_received_by_check CHECK ((length(btrim(received_by)) > 0))
);


--
-- Name: suppliers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.suppliers (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    contact_name text,
    phone text,
    email text,
    address text,
    notes text,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    contato text,
    CONSTRAINT suppliers_name_check CHECK (((length(btrim(name)) >= 2) AND (length(btrim(name)) <= 180)))
);


--
-- Name: sync_runs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sync_runs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    source_name text NOT NULL,
    status text NOT NULL,
    rows_seen integer DEFAULT 0 NOT NULL,
    rows_written integer DEFAULT 0 NOT NULL,
    error_message text,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    finished_at timestamp with time zone
);


--
-- Name: system_requirements; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.system_requirements (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    text text NOT NULL,
    status text DEFAULT 'registrado'::text NOT NULL,
    created_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT system_requirements_status_check CHECK ((status = ANY (ARRAY['registrado'::text, 'em_analise'::text, 'planejado'::text, 'concluido'::text, 'cancelado'::text]))),
    CONSTRAINT system_requirements_text_check CHECK (((length(btrim(text)) >= 3) AND (length(text) <= 4000)))
);


--
-- Name: wa4_activation; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.wa4_activation (
    id integer NOT NULL,
    sender text NOT NULL,
    receiver text,
    provider text,
    session_name text,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    used_at timestamp with time zone
);


--
-- Name: wa4_activation_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.wa4_activation_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: wa4_activation_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.wa4_activation_id_seq OWNED BY public.wa4_activation.id;


--
-- Name: wa4_assistant_messages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.wa4_assistant_messages (
    message_id text NOT NULL,
    sender text NOT NULL,
    session_id bigint,
    reply_text text,
    handled_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: wa4_assistant_outbox; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.wa4_assistant_outbox (
    id bigint NOT NULL,
    session_id bigint,
    sender text NOT NULL,
    chat_id text NOT NULL,
    text text NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    sent_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    message_kind text DEFAULT 'text'::text NOT NULL,
    list_payload jsonb,
    CONSTRAINT wa4_assistant_outbox_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'sending'::text, 'sent'::text, 'failed'::text, 'cancelled'::text])))
);


--
-- Name: wa4_assistant_outbox_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.wa4_assistant_outbox_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: wa4_assistant_outbox_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.wa4_assistant_outbox_id_seq OWNED BY public.wa4_assistant_outbox.id;


--
-- Name: wa4_assistant_sessions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.wa4_assistant_sessions (
    id bigint NOT NULL,
    sender text NOT NULL,
    queue_id bigint,
    order_id uuid,
    reported_name text NOT NULL,
    reported_phone text,
    customer_id uuid,
    stage text NOT NULL,
    candidate_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    last_prompt text,
    last_reply text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT wa4_assistant_sessions_stage_check CHECK ((stage = ANY (ARRAY['confirm_client'::text, 'not_found'::text, 'ambiguous'::text, 'awaiting_phone'::text, 'awaiting_name'::text, 'resolved'::text, 'dismissed'::text])))
);


--
-- Name: wa4_assistant_sessions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.wa4_assistant_sessions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: wa4_assistant_sessions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.wa4_assistant_sessions_id_seq OWNED BY public.wa4_assistant_sessions.id;


--
-- Name: wa4_intake_conversations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.wa4_intake_conversations (
    id integer NOT NULL,
    sender text NOT NULL,
    stage text DEFAULT 'asked'::text NOT NULL,
    queue_id bigint,
    customer_name text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: wa4_intake_conversations_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.wa4_intake_conversations_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: wa4_intake_conversations_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.wa4_intake_conversations_id_seq OWNED BY public.wa4_intake_conversations.id;


--
-- Name: wa4_sender_start; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.wa4_sender_start (
    sender text NOT NULL,
    receiver text NOT NULL,
    provider text NOT NULL,
    session_name text NOT NULL,
    start_epoch bigint NOT NULL,
    recorded_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    watermark bigint NOT NULL,
    cursor_revision text NOT NULL,
    cursor_updated_at timestamp with time zone NOT NULL,
    CONSTRAINT wa4_sender_start_check CHECK ((to_timestamp((start_epoch)::double precision) > recorded_at))
);


--
-- Name: warranties; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warranties (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    warranty_number bigint NOT NULL,
    order_item_id uuid NOT NULL,
    status text DEFAULT 'ativa'::text NOT NULL,
    coverage_days integer NOT NULL,
    starts_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    serial_number text,
    terms text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT warranties_check CHECK ((expires_at >= starts_at)),
    CONSTRAINT warranties_coverage_days_check CHECK ((coverage_days > 0)),
    CONSTRAINT warranties_status_check CHECK ((status = ANY (ARRAY['ativa'::text, 'acionada'::text, 'encerrada'::text, 'expirada'::text, 'cancelada'::text])))
);


--
-- Name: warranties_warranty_number_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warranties ALTER COLUMN warranty_number ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warranties_warranty_number_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warranty_claim_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warranty_claim_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    claim_id uuid NOT NULL,
    event_type text NOT NULL,
    description text NOT NULL,
    created_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT warranty_claim_events_description_check CHECK ((length(btrim(description)) > 0))
);


--
-- Name: warranty_claims; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warranty_claims (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    request_number bigint NOT NULL,
    warranty_id uuid NOT NULL,
    order_item_id uuid NOT NULL,
    customer_id uuid NOT NULL,
    supplier_id uuid,
    supplier_name_snapshot text NOT NULL,
    purchase_date date NOT NULL,
    customer_name_snapshot text NOT NULL,
    customer_phone_snapshot text NOT NULL,
    product_name_snapshot text NOT NULL,
    defect_description text NOT NULL,
    supplier_protocol text,
    status text DEFAULT 'registrada'::text NOT NULL,
    created_by text,
    sent_to_supplier_at timestamp with time zone,
    resolved_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT warranty_claims_customer_name_snapshot_check CHECK ((length(btrim(customer_name_snapshot)) > 0)),
    CONSTRAINT warranty_claims_defect_description_check CHECK ((length(btrim(defect_description)) >= 2)),
    CONSTRAINT warranty_claims_product_name_snapshot_check CHECK ((length(btrim(product_name_snapshot)) > 0)),
    CONSTRAINT warranty_claims_status_check CHECK ((status = ANY (ARRAY['registrada'::text, 'em_analise'::text, 'enviada_fornecedor'::text, 'aprovada'::text, 'recusada'::text, 'trocada'::text, 'reparada'::text, 'encerrada'::text, 'cancelada'::text]))),
    CONSTRAINT warranty_claims_supplier_name_snapshot_check CHECK ((length(btrim(supplier_name_snapshot)) > 0))
);


--
-- Name: warranty_claims_request_number_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warranty_claims ALTER COLUMN request_number ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.warranty_claims_request_number_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warranty_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warranty_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    warranty_id uuid NOT NULL,
    event_type text NOT NULL,
    description text NOT NULL,
    created_by text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT warranty_events_description_check CHECK ((length(btrim(description)) > 0)),
    CONSTRAINT warranty_events_event_type_check CHECK ((event_type = ANY (ARRAY['criada'::text, 'acionada'::text, 'em_analise'::text, 'aprovada'::text, 'recusada'::text, 'substituida'::text, 'reparada'::text, 'encerrada'::text, 'nota'::text])))
);


--
-- Name: purchase_list_items; Type: TABLE; Schema: purchasing; Owner: -
--

CREATE TABLE purchasing.purchase_list_items (
    id bigint NOT NULL,
    list_id bigint NOT NULL,
    product_id bigint NOT NULL,
    suggested_quantity numeric(14,3),
    requested_quantity numeric(14,3),
    reason text,
    priority integer DEFAULT 100 NOT NULL,
    source text DEFAULT 'MANUAL'::text NOT NULL,
    status text DEFAULT 'NEEDED'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT purchasing_list_item_status_ck CHECK ((status = ANY (ARRAY['NEEDED'::text, 'QUOTING'::text, 'ORDERED'::text, 'PARTIAL'::text, 'RECEIVED'::text, 'CANCELLED'::text])))
);


--
-- Name: purchase_list_items_id_seq; Type: SEQUENCE; Schema: purchasing; Owner: -
--

CREATE SEQUENCE purchasing.purchase_list_items_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: purchase_list_items_id_seq; Type: SEQUENCE OWNED BY; Schema: purchasing; Owner: -
--

ALTER SEQUENCE purchasing.purchase_list_items_id_seq OWNED BY purchasing.purchase_list_items.id;


--
-- Name: purchase_lists; Type: TABLE; Schema: purchasing; Owner: -
--

CREATE TABLE purchasing.purchase_lists (
    id bigint NOT NULL,
    title text NOT NULL,
    status text DEFAULT 'OPEN'::text NOT NULL,
    created_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    closed_at timestamp with time zone,
    CONSTRAINT purchasing_list_status_ck CHECK ((status = ANY (ARRAY['OPEN'::text, 'ORDERING'::text, 'CLOSED'::text, 'CANCELLED'::text])))
);


--
-- Name: purchase_lists_id_seq; Type: SEQUENCE; Schema: purchasing; Owner: -
--

CREATE SEQUENCE purchasing.purchase_lists_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: purchase_lists_id_seq; Type: SEQUENCE OWNED BY; Schema: purchasing; Owner: -
--

ALTER SEQUENCE purchasing.purchase_lists_id_seq OWNED BY purchasing.purchase_lists.id;


--
-- Name: purchase_order_items; Type: TABLE; Schema: purchasing; Owner: -
--

CREATE TABLE purchasing.purchase_order_items (
    id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    product_id bigint NOT NULL,
    quantity_ordered numeric(14,3) NOT NULL,
    quantity_received numeric(14,3) DEFAULT 0 NOT NULL,
    cost_unit numeric(14,2),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: purchase_order_items_id_seq; Type: SEQUENCE; Schema: purchasing; Owner: -
--

CREATE SEQUENCE purchasing.purchase_order_items_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: purchase_order_items_id_seq; Type: SEQUENCE OWNED BY; Schema: purchasing; Owner: -
--

ALTER SEQUENCE purchasing.purchase_order_items_id_seq OWNED BY purchasing.purchase_order_items.id;


--
-- Name: purchase_orders; Type: TABLE; Schema: purchasing; Owner: -
--

CREATE TABLE purchasing.purchase_orders (
    id bigint NOT NULL,
    purchase_number text NOT NULL,
    supplier_id bigint,
    status text DEFAULT 'DRAFT'::text NOT NULL,
    total_estimated numeric(14,2),
    ordered_by text,
    ordered_at timestamp with time zone,
    received_at timestamp with time zone,
    notes text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT purchasing_order_status_ck CHECK ((status = ANY (ARRAY['DRAFT'::text, 'SENT'::text, 'PARTIAL'::text, 'RECEIVED'::text, 'CANCELLED'::text])))
);


--
-- Name: purchase_orders_id_seq; Type: SEQUENCE; Schema: purchasing; Owner: -
--

CREATE SEQUENCE purchasing.purchase_orders_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: purchase_orders_id_seq; Type: SEQUENCE OWNED BY; Schema: purchasing; Owner: -
--

ALTER SEQUENCE purchasing.purchase_orders_id_seq OWNED BY purchasing.purchase_orders.id;


--
-- Name: suppliers; Type: TABLE; Schema: purchasing; Owner: -
--

CREATE TABLE purchasing.suppliers (
    id bigint NOT NULL,
    name text NOT NULL,
    trade_name text,
    phone_e164 text,
    email text,
    document text,
    notes text,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: suppliers_id_seq; Type: SEQUENCE; Schema: purchasing; Owner: -
--

CREATE SEQUENCE purchasing.suppliers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: suppliers_id_seq; Type: SEQUENCE OWNED BY; Schema: purchasing; Owner: -
--

ALTER SEQUENCE purchasing.suppliers_id_seq OWNED BY purchasing.suppliers.id;


--
-- Name: cash_movements; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.cash_movements (
    id bigint NOT NULL,
    cash_session_id bigint NOT NULL,
    movement_type text NOT NULL,
    amount numeric(14,2) NOT NULL,
    reference_type text,
    reference_id text,
    reason text,
    actor bigint,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT sales_cash_movement_type_ck CHECK ((movement_type = ANY (ARRAY['SALE'::text, 'SUPPLY'::text, 'WITHDRAWAL'::text, 'REFUND'::text, 'ADJUSTMENT'::text])))
);


--
-- Name: cash_movements_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.cash_movements_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: cash_movements_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.cash_movements_id_seq OWNED BY sales.cash_movements.id;


--
-- Name: cash_sessions; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.cash_sessions (
    id bigint NOT NULL,
    opened_by bigint,
    opened_at timestamp with time zone DEFAULT now() NOT NULL,
    opening_amount numeric(14,2) DEFAULT 0 NOT NULL,
    status text DEFAULT 'OPEN'::text NOT NULL,
    closed_by bigint,
    closed_at timestamp with time zone,
    closing_amount numeric(14,2),
    notes text,
    CONSTRAINT sales_cash_status_ck CHECK ((status = ANY (ARRAY['OPEN'::text, 'CLOSED'::text])))
);


--
-- Name: cash_sessions_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.cash_sessions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: cash_sessions_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.cash_sessions_id_seq OWNED BY sales.cash_sessions.id;


--
-- Name: delivery_methods; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.delivery_methods (
    id bigint NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT sales_delivery_methods_name_ck CHECK ((length(btrim(name)) >= 2))
);


--
-- Name: delivery_methods_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.delivery_methods_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: delivery_methods_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.delivery_methods_id_seq OWNED BY sales.delivery_methods.id;


--
-- Name: order_events; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.order_events (
    id bigint NOT NULL,
    order_id bigint NOT NULL,
    event_type text NOT NULL,
    actor text,
    old_value jsonb,
    new_value jsonb,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: order_events_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.order_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: order_events_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.order_events_id_seq OWNED BY sales.order_events.id;


--
-- Name: order_item_modifiers; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.order_item_modifiers (
    id bigint NOT NULL,
    order_item_id bigint NOT NULL,
    modifier_key text NOT NULL,
    modifier_value text NOT NULL,
    price_delta numeric(14,2) DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: order_item_modifiers_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.order_item_modifiers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: order_item_modifiers_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.order_item_modifiers_id_seq OWNED BY sales.order_item_modifiers.id;


--
-- Name: order_items; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.order_items (
    id bigint NOT NULL,
    order_id bigint NOT NULL,
    product_id bigint,
    product_code_snapshot text NOT NULL,
    product_name_snapshot text NOT NULL,
    quantity numeric(14,3) NOT NULL,
    unit_price_snapshot numeric(14,2) NOT NULL,
    subtotal numeric(14,2) NOT NULL,
    warranty_policy_name_snapshot text,
    warranty_duration_value_snapshot integer,
    warranty_duration_unit_snapshot text,
    tracking_mode_snapshot text DEFAULT 'QUANTITY'::text NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT sales_order_item_qty_ck CHECK ((quantity > (0)::numeric))
);


--
-- Name: order_items_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.order_items_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: order_items_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.order_items_id_seq OWNED BY sales.order_items.id;


--
-- Name: order_number_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.order_number_seq
    START WITH 1000
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: order_operation_details; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.order_operation_details (
    order_id bigint NOT NULL,
    order_type text DEFAULT 'RETIRADA'::text NOT NULL,
    delivery_method_id bigint,
    delivery_method_name_snapshot text,
    seller text,
    payment_method text,
    amount_received numeric(14,2),
    change_due numeric(14,2) DEFAULT 0 NOT NULL,
    customer_name_snapshot text,
    customer_phone_snapshot text,
    customer_document_snapshot text,
    customer_address_snapshot text,
    pix_key_snapshot text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT sales_order_operation_amount_ck CHECK (((amount_received IS NULL) OR (amount_received >= (0)::numeric))),
    CONSTRAINT sales_order_operation_change_ck CHECK ((change_due >= (0)::numeric)),
    CONSTRAINT sales_order_operation_type_ck CHECK ((order_type = ANY (ARRAY['ENTREGA'::text, 'RETIRADA'::text])))
);


--
-- Name: orders; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.orders (
    id bigint NOT NULL,
    order_number text NOT NULL,
    client_id bigint,
    source_channel text DEFAULT 'PANEL'::text NOT NULL,
    source_session text,
    status text DEFAULT 'BUILDING'::text NOT NULL,
    responsible_collaborator_id bigint,
    subtotal numeric(14,2) DEFAULT 0 NOT NULL,
    discount_total numeric(14,2) DEFAULT 0 NOT NULL,
    total numeric(14,2) DEFAULT 0 NOT NULL,
    notes text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    confirmed_at timestamp with time zone,
    cancelled_at timestamp with time zone,
    CONSTRAINT sales_order_status_ck CHECK ((status = ANY (ARRAY['BUILDING'::text, 'REVIEWING'::text, 'WAITING_LAST_ITEM'::text, 'CONFIRMED'::text, 'SEPARATING'::text, 'READY'::text, 'COMPLETED'::text, 'CANCELLED'::text])))
);


--
-- Name: orders_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.orders_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: orders_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.orders_id_seq OWNED BY sales.orders.id;


--
-- Name: payment_cash_details; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.payment_cash_details (
    payment_id bigint NOT NULL,
    amount_received numeric(14,2) NOT NULL,
    change_due numeric(14,2) DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT payment_cash_details_amount_received_check CHECK ((amount_received >= (0)::numeric)),
    CONSTRAINT payment_cash_details_change_due_check CHECK ((change_due >= (0)::numeric))
);


--
-- Name: payments; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.payments (
    id bigint NOT NULL,
    sale_id bigint NOT NULL,
    payment_method text NOT NULL,
    amount numeric(14,2) NOT NULL,
    status text DEFAULT 'CONFIRMED'::text NOT NULL,
    reference_text text,
    received_by bigint,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT sales_payment_status_ck CHECK ((status = ANY (ARRAY['PENDING'::text, 'CONFIRMED'::text, 'REFUNDED'::text, 'CANCELLED'::text])))
);


--
-- Name: payments_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.payments_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: payments_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.payments_id_seq OWNED BY sales.payments.id;


--
-- Name: return_items; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.return_items (
    id bigint NOT NULL,
    return_id bigint NOT NULL,
    sale_item_id bigint NOT NULL,
    quantity numeric(14,3) NOT NULL,
    unit_id bigint,
    return_to_stock boolean,
    condition_text text,
    resolution text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    product_id bigint,
    product_code_snapshot text,
    product_name_snapshot text,
    refund_amount numeric(14,2) DEFAULT 0 NOT NULL
);


--
-- Name: return_items_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.return_items_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: return_items_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.return_items_id_seq OWNED BY sales.return_items.id;


--
-- Name: return_number_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.return_number_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: returns; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.returns (
    id bigint NOT NULL,
    return_number text NOT NULL,
    sale_id bigint NOT NULL,
    client_id bigint,
    status text DEFAULT 'OPEN'::text NOT NULL,
    reason text,
    resolution text,
    opened_by bigint,
    opened_at timestamp with time zone DEFAULT now() NOT NULL,
    closed_at timestamp with time zone,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    notes text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT sales_return_status_ck CHECK ((status = ANY (ARRAY['OPEN'::text, 'APPROVED'::text, 'REJECTED'::text, 'COMPLETED'::text, 'CANCELLED'::text])))
);


--
-- Name: returns_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.returns_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: returns_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.returns_id_seq OWNED BY sales.returns.id;


--
-- Name: sale_item_units; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.sale_item_units (
    sale_item_id bigint NOT NULL,
    unit_id bigint NOT NULL
);


--
-- Name: sale_items; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.sale_items (
    id bigint NOT NULL,
    sale_id bigint NOT NULL,
    product_id bigint,
    product_code_snapshot text NOT NULL,
    product_name_snapshot text NOT NULL,
    quantity numeric(14,3) NOT NULL,
    unit_price_snapshot numeric(14,2) NOT NULL,
    subtotal numeric(14,2) NOT NULL,
    warranty_policy_name_snapshot text,
    warranty_duration_value_snapshot integer,
    warranty_duration_unit_snapshot text,
    warranty_started_at timestamp with time zone,
    warranty_expires_at timestamp with time zone,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL
);


--
-- Name: sale_items_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.sale_items_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: sale_items_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.sale_items_id_seq OWNED BY sales.sale_items.id;


--
-- Name: sale_number_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.sale_number_seq
    START WITH 1000
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: sales; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.sales (
    id bigint NOT NULL,
    sale_number text NOT NULL,
    order_id bigint,
    client_id bigint,
    status text DEFAULT 'OPEN'::text NOT NULL,
    subtotal numeric(14,2) DEFAULT 0 NOT NULL,
    discount_total numeric(14,2) DEFAULT 0 NOT NULL,
    total numeric(14,2) DEFAULT 0 NOT NULL,
    sold_by bigint,
    sold_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT sales_sale_status_ck CHECK ((status = ANY (ARRAY['OPEN'::text, 'PAID'::text, 'PARTIAL_RETURN'::text, 'RETURNED'::text, 'CANCELLED'::text])))
);


--
-- Name: sales_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.sales_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: sales_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.sales_id_seq OWNED BY sales.sales.id;


--
-- Name: warranty_claims; Type: TABLE; Schema: sales; Owner: -
--

CREATE TABLE sales.warranty_claims (
    id bigint NOT NULL,
    sale_item_id bigint NOT NULL,
    unit_id bigint,
    client_id bigint,
    status text DEFAULT 'OPEN'::text NOT NULL,
    issue_text text NOT NULL,
    decision text,
    replacement_unit_id bigint,
    opened_by bigint,
    opened_at timestamp with time zone DEFAULT now() NOT NULL,
    closed_at timestamp with time zone,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT sales_warranty_claim_status_ck CHECK ((status = ANY (ARRAY['OPEN'::text, 'ANALYSIS'::text, 'APPROVED'::text, 'REJECTED'::text, 'COMPLETED'::text, 'CANCELLED'::text])))
);


--
-- Name: warranty_claims_id_seq; Type: SEQUENCE; Schema: sales; Owner: -
--

CREATE SEQUENCE sales.warranty_claims_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: warranty_claims_id_seq; Type: SEQUENCE OWNED BY; Schema: sales; Owner: -
--

ALTER SEQUENCE sales.warranty_claims_id_seq OWNED BY sales.warranty_claims.id;


--
-- Name: telas_google; Type: TABLE; Schema: staging; Owner: -
--

CREATE UNLOGGED TABLE staging.telas_google (
    sku text,
    produto text,
    valor numeric(12,2),
    disponibilidade text,
    cor text,
    aro text,
    chave text,
    product_id uuid,
    nome_final text,
    brand_id uuid
);


--
-- Name: brands id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.brands ALTER COLUMN id SET DEFAULT nextval('catalog.brands_id_seq'::regclass);


--
-- Name: categories id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.categories ALTER COLUMN id SET DEFAULT nextval('catalog.categories_id_seq'::regclass);


--
-- Name: device_models id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.device_models ALTER COLUMN id SET DEFAULT nextval('catalog.device_models_id_seq'::regclass);


--
-- Name: import_batches id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.import_batches ALTER COLUMN id SET DEFAULT nextval('catalog.import_batches_id_seq'::regclass);


--
-- Name: inventory_lots id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.inventory_lots ALTER COLUMN id SET DEFAULT nextval('catalog.inventory_lots_id_seq'::regclass);


--
-- Name: inventory_units id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.inventory_units ALTER COLUMN id SET DEFAULT nextval('catalog.inventory_units_id_seq'::regclass);


--
-- Name: product_aliases id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_aliases ALTER COLUMN id SET DEFAULT nextval('catalog.product_aliases_id_seq'::regclass);


--
-- Name: product_attributes id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_attributes ALTER COLUMN id SET DEFAULT nextval('catalog.product_attributes_id_seq'::regclass);


--
-- Name: product_families id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_families ALTER COLUMN id SET DEFAULT nextval('catalog.product_families_id_seq'::regclass);


--
-- Name: product_identifiers id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_identifiers ALTER COLUMN id SET DEFAULT nextval('catalog.product_identifiers_id_seq'::regclass);


--
-- Name: product_images id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_images ALTER COLUMN id SET DEFAULT nextval('catalog.product_images_id_seq'::regclass);


--
-- Name: product_sources id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_sources ALTER COLUMN id SET DEFAULT nextval('catalog.product_sources_id_seq'::regclass);


--
-- Name: products id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.products ALTER COLUMN id SET DEFAULT nextval('catalog.products_id_seq'::regclass);


--
-- Name: stock_movements id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.stock_movements ALTER COLUMN id SET DEFAULT nextval('catalog.stock_movements_id_seq'::regclass);


--
-- Name: sync_conflicts id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.sync_conflicts ALTER COLUMN id SET DEFAULT nextval('catalog.sync_conflicts_id_seq'::regclass);


--
-- Name: sync_outbox id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.sync_outbox ALTER COLUMN id SET DEFAULT nextval('catalog.sync_outbox_id_seq'::regclass);


--
-- Name: unit_events id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.unit_events ALTER COLUMN id SET DEFAULT nextval('catalog.unit_events_id_seq'::regclass);


--
-- Name: warranty_policies id; Type: DEFAULT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.warranty_policies ALTER COLUMN id SET DEFAULT nextval('catalog.warranty_policies_id_seq'::regclass);


--
-- Name: attendance_messages id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.attendance_messages ALTER COLUMN id SET DEFAULT nextval('ops.attendance_messages_id_seq'::regclass);


--
-- Name: attendances id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.attendances ALTER COLUMN id SET DEFAULT nextval('ops.attendances_id_seq'::regclass);


--
-- Name: audit_log id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.audit_log ALTER COLUMN id SET DEFAULT nextval('ops.audit_log_id_seq'::regclass);


--
-- Name: bot_ai_providers id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_ai_providers ALTER COLUMN id SET DEFAULT nextval('ops.bot_ai_providers_id_seq'::regclass);


--
-- Name: bot_association_types id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_association_types ALTER COLUMN id SET DEFAULT nextval('ops.bot_association_types_id_seq'::regclass);


--
-- Name: bot_behavior_rules id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_behavior_rules ALTER COLUMN id SET DEFAULT nextval('ops.bot_behavior_rules_id_seq'::regclass);


--
-- Name: bot_dictionary_releases id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_dictionary_releases ALTER COLUMN id SET DEFAULT nextval('ops.bot_dictionary_releases_id_seq'::regclass);


--
-- Name: bot_dictionary_terms id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_dictionary_terms ALTER COLUMN id SET DEFAULT nextval('ops.bot_dictionary_terms_id_seq'::regclass);


--
-- Name: bot_ignored_terms id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_ignored_terms ALTER COLUMN id SET DEFAULT nextval('ops.bot_ignored_terms_id_seq'::regclass);


--
-- Name: bot_interpretation_events id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_interpretation_events ALTER COLUMN id SET DEFAULT nextval('ops.bot_interpretation_events_id_seq'::regclass);


--
-- Name: bot_learning_cases id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_learning_cases ALTER COLUMN id SET DEFAULT nextval('ops.bot_learning_cases_id_seq'::regclass);


--
-- Name: bot_order_quarantine id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_order_quarantine ALTER COLUMN id SET DEFAULT nextval('ops.bot_order_quarantine_id_seq'::regclass);


--
-- Name: client_identities id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.client_identities ALTER COLUMN id SET DEFAULT nextval('ops.client_identities_id_seq'::regclass);


--
-- Name: clients id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.clients ALTER COLUMN id SET DEFAULT nextval('ops.clients_id_seq'::regclass);


--
-- Name: collaborator_presence_events id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_presence_events ALTER COLUMN id SET DEFAULT nextval('ops.collaborator_presence_events_id_seq'::regclass);


--
-- Name: device_pair_tokens id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.device_pair_tokens ALTER COLUMN id SET DEFAULT nextval('ops.device_pair_tokens_id_seq'::regclass);


--
-- Name: help_pending_events id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.help_pending_events ALTER COLUMN id SET DEFAULT nextval('ops.help_pending_events_id_seq'::regclass);


--
-- Name: help_pendings id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.help_pendings ALTER COLUMN id SET DEFAULT nextval('ops.help_pendings_id_seq'::regclass);


--
-- Name: internal_numbers id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.internal_numbers ALTER COLUMN id SET DEFAULT nextval('ops.internal_numbers_id_seq'::regclass);


--
-- Name: operational_groups id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.operational_groups ALTER COLUMN id SET DEFAULT nextval('ops.operational_groups_id_seq'::regclass);


--
-- Name: platform_users id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.platform_users ALTER COLUMN id SET DEFAULT nextval('ops.platform_users_id_seq'::regclass);


--
-- Name: schema_version id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.schema_version ALTER COLUMN id SET DEFAULT nextval('ops.schema_version_id_seq'::regclass);


--
-- Name: workstation_sessions id; Type: DEFAULT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.workstation_sessions ALTER COLUMN id SET DEFAULT nextval('ops.workstation_sessions_id_seq'::regclass);


--
-- Name: bot_fallback_audit id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bot_fallback_audit ALTER COLUMN id SET DEFAULT nextval('public.bot_fallback_audit_id_seq'::regclass);


--
-- Name: bot_product_aliases id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bot_product_aliases ALTER COLUMN id SET DEFAULT nextval('public.bot_product_aliases_id_seq'::regclass);


--
-- Name: contact_aliases id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.contact_aliases ALTER COLUMN id SET DEFAULT nextval('public.contact_aliases_id_seq'::regclass);


--
-- Name: intervencoes id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.intervencoes ALTER COLUMN id SET DEFAULT nextval('public.intervencoes_id_seq'::regclass);


--
-- Name: print_agent_print_logs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_print_logs ALTER COLUMN id SET DEFAULT nextval('public.print_agent_print_logs_id_seq'::regclass);


--
-- Name: produtos id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.produtos ALTER COLUMN id SET DEFAULT nextval('public.produtos_id_seq'::regclass);


--
-- Name: promotional_programs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.promotional_programs ALTER COLUMN id SET DEFAULT nextval('public.promotional_programs_id_seq'::regclass);


--
-- Name: promotional_sent_log id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.promotional_sent_log ALTER COLUMN id SET DEFAULT nextval('public.promotional_sent_log_id_seq'::regclass);


--
-- Name: sales_quotes quote_number; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_quotes ALTER COLUMN quote_number SET DEFAULT nextval('public.sales_quotes_quote_number_seq'::regclass);


--
-- Name: sincronizacoes id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sincronizacoes ALTER COLUMN id SET DEFAULT nextval('public.sincronizacoes_id_seq'::regclass);


--
-- Name: wa4_activation id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_activation ALTER COLUMN id SET DEFAULT nextval('public.wa4_activation_id_seq'::regclass);


--
-- Name: wa4_assistant_outbox id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_assistant_outbox ALTER COLUMN id SET DEFAULT nextval('public.wa4_assistant_outbox_id_seq'::regclass);


--
-- Name: wa4_assistant_sessions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_assistant_sessions ALTER COLUMN id SET DEFAULT nextval('public.wa4_assistant_sessions_id_seq'::regclass);


--
-- Name: wa4_intake_conversations id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_intake_conversations ALTER COLUMN id SET DEFAULT nextval('public.wa4_intake_conversations_id_seq'::regclass);


--
-- Name: purchase_list_items id; Type: DEFAULT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_list_items ALTER COLUMN id SET DEFAULT nextval('purchasing.purchase_list_items_id_seq'::regclass);


--
-- Name: purchase_lists id; Type: DEFAULT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_lists ALTER COLUMN id SET DEFAULT nextval('purchasing.purchase_lists_id_seq'::regclass);


--
-- Name: purchase_order_items id; Type: DEFAULT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_order_items ALTER COLUMN id SET DEFAULT nextval('purchasing.purchase_order_items_id_seq'::regclass);


--
-- Name: purchase_orders id; Type: DEFAULT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_orders ALTER COLUMN id SET DEFAULT nextval('purchasing.purchase_orders_id_seq'::regclass);


--
-- Name: suppliers id; Type: DEFAULT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.suppliers ALTER COLUMN id SET DEFAULT nextval('purchasing.suppliers_id_seq'::regclass);


--
-- Name: cash_movements id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.cash_movements ALTER COLUMN id SET DEFAULT nextval('sales.cash_movements_id_seq'::regclass);


--
-- Name: cash_sessions id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.cash_sessions ALTER COLUMN id SET DEFAULT nextval('sales.cash_sessions_id_seq'::regclass);


--
-- Name: delivery_methods id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.delivery_methods ALTER COLUMN id SET DEFAULT nextval('sales.delivery_methods_id_seq'::regclass);


--
-- Name: order_events id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_events ALTER COLUMN id SET DEFAULT nextval('sales.order_events_id_seq'::regclass);


--
-- Name: order_item_modifiers id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_item_modifiers ALTER COLUMN id SET DEFAULT nextval('sales.order_item_modifiers_id_seq'::regclass);


--
-- Name: order_items id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_items ALTER COLUMN id SET DEFAULT nextval('sales.order_items_id_seq'::regclass);


--
-- Name: orders id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.orders ALTER COLUMN id SET DEFAULT nextval('sales.orders_id_seq'::regclass);


--
-- Name: payments id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.payments ALTER COLUMN id SET DEFAULT nextval('sales.payments_id_seq'::regclass);


--
-- Name: return_items id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.return_items ALTER COLUMN id SET DEFAULT nextval('sales.return_items_id_seq'::regclass);


--
-- Name: returns id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.returns ALTER COLUMN id SET DEFAULT nextval('sales.returns_id_seq'::regclass);


--
-- Name: sale_items id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sale_items ALTER COLUMN id SET DEFAULT nextval('sales.sale_items_id_seq'::regclass);


--
-- Name: sales id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sales ALTER COLUMN id SET DEFAULT nextval('sales.sales_id_seq'::regclass);


--
-- Name: warranty_claims id; Type: DEFAULT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.warranty_claims ALTER COLUMN id SET DEFAULT nextval('sales.warranty_claims_id_seq'::regclass);


--
-- Name: battery_model_code_alias_update_audit battery_model_code_alias_update_audit_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.battery_model_code_alias_update_audit
    ADD CONSTRAINT battery_model_code_alias_update_audit_pkey PRIMARY KEY (dataset_version, mapping_id);


--
-- Name: battery_model_code_compatibility battery_model_code_compatibility_dataset_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.battery_model_code_compatibility
    ADD CONSTRAINT battery_model_code_compatibility_dataset_key UNIQUE (dataset_version, battery_code_normalized, manufacturer, model_key, technical_codes_key);


--
-- Name: battery_model_code_compatibility battery_model_code_compatibility_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.battery_model_code_compatibility
    ADD CONSTRAINT battery_model_code_compatibility_pkey PRIMARY KEY (mapping_id);


--
-- Name: battery_model_code_product_assignment_audit battery_model_code_product_assignment_audit_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.battery_model_code_product_assignment_audit
    ADD CONSTRAINT battery_model_code_product_assignment_audit_pkey PRIMARY KEY (product_id, dataset_version);


--
-- Name: bot_compat_resolvida bot_compat_resolvida_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.bot_compat_resolvida
    ADD CONSTRAINT bot_compat_resolvida_pkey PRIMARY KEY (product_id);


--
-- Name: brands brands_normalized_name_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.brands
    ADD CONSTRAINT brands_normalized_name_key UNIQUE (normalized_name);


--
-- Name: brands brands_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.brands
    ADD CONSTRAINT brands_pkey PRIMARY KEY (id);


--
-- Name: catalog_product_mirror_reconciliations catalog_product_mirror_reconciliations_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.catalog_product_mirror_reconciliations
    ADD CONSTRAINT catalog_product_mirror_reconciliations_pkey PRIMARY KEY (revision);


--
-- Name: categories categories_code_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.categories
    ADD CONSTRAINT categories_code_key UNIQUE (code);


--
-- Name: categories categories_normalized_name_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.categories
    ADD CONSTRAINT categories_normalized_name_key UNIQUE (normalized_name);


--
-- Name: categories categories_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.categories
    ADD CONSTRAINT categories_pkey PRIMARY KEY (id);


--
-- Name: device_compatibility_added_models device_compatibility_added_models_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.device_compatibility_added_models
    ADD CONSTRAINT device_compatibility_added_models_pkey PRIMARY KEY (brand_name, normalized_name);


--
-- Name: device_compatibility_group device_compatibility_group_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.device_compatibility_group
    ADD CONSTRAINT device_compatibility_group_pkey PRIMARY KEY (group_key, model_key);


--
-- Name: device_models device_models_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.device_models
    ADD CONSTRAINT device_models_pkey PRIMARY KEY (id);


--
-- Name: import_batches import_batches_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.import_batches
    ADD CONSTRAINT import_batches_pkey PRIMARY KEY (id);


--
-- Name: inventory_balance inventory_balance_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.inventory_balance
    ADD CONSTRAINT inventory_balance_pkey PRIMARY KEY (product_id);


--
-- Name: inventory_lots inventory_lots_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.inventory_lots
    ADD CONSTRAINT inventory_lots_pkey PRIMARY KEY (id);


--
-- Name: inventory_lots inventory_lots_product_id_lot_code_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.inventory_lots
    ADD CONSTRAINT inventory_lots_product_id_lot_code_key UNIQUE (product_id, lot_code);


--
-- Name: inventory_units inventory_units_internal_serial_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.inventory_units
    ADD CONSTRAINT inventory_units_internal_serial_key UNIQUE (internal_serial);


--
-- Name: inventory_units inventory_units_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.inventory_units
    ADD CONSTRAINT inventory_units_pkey PRIMARY KEY (id);


--
-- Name: manufacturer_code_lookup manufacturer_code_lookup_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.manufacturer_code_lookup
    ADD CONSTRAINT manufacturer_code_lookup_pkey PRIMARY KEY (model_key);


--
-- Name: master_lists_added_aliases_20261124 master_lists_added_aliases_20261124_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.master_lists_added_aliases_20261124
    ADD CONSTRAINT master_lists_added_aliases_20261124_pkey PRIMARY KEY (device_model_id, normalized_alias);


--
-- Name: master_lists_added_device_models_20261124 master_lists_added_device_models_20261124_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.master_lists_added_device_models_20261124
    ADD CONSTRAINT master_lists_added_device_models_20261124_pkey PRIMARY KEY (id);


--
-- Name: model_compatibility_inventory model_compatibility_inventory_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.model_compatibility_inventory
    ADD CONSTRAINT model_compatibility_inventory_pkey PRIMARY KEY (compatibility_key);


--
-- Name: model_normalization_inventory model_normalization_inventory_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.model_normalization_inventory
    ADD CONSTRAINT model_normalization_inventory_pkey PRIMARY KEY (inventory_key);


--
-- Name: model_normalization_runtime_audit model_normalization_runtime_a_batch_id_operation_product_id_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.model_normalization_runtime_audit
    ADD CONSTRAINT model_normalization_runtime_a_batch_id_operation_product_id_key UNIQUE (batch_id, operation, product_id, device_model_id);


--
-- Name: model_normalization_runtime_audit model_normalization_runtime_audit_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.model_normalization_runtime_audit
    ADD CONSTRAINT model_normalization_runtime_audit_pkey PRIMARY KEY (audit_id);


--
-- Name: owner_reference_reconciliations owner_reference_reconciliations_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.owner_reference_reconciliations
    ADD CONSTRAINT owner_reference_reconciliations_pkey PRIMARY KEY (revision);


--
-- Name: product_aliases product_aliases_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_aliases
    ADD CONSTRAINT product_aliases_pkey PRIMARY KEY (id);


--
-- Name: product_aliases product_aliases_product_id_normalized_alias_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_aliases
    ADD CONSTRAINT product_aliases_product_id_normalized_alias_key UNIQUE (product_id, normalized_alias);


--
-- Name: product_attributes product_attributes_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_attributes
    ADD CONSTRAINT product_attributes_pkey PRIMARY KEY (id);


--
-- Name: product_attributes product_attributes_product_id_attribute_key_attribute_value_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_attributes
    ADD CONSTRAINT product_attributes_product_id_attribute_key_attribute_value_key UNIQUE (product_id, attribute_key, attribute_value);


--
-- Name: product_families product_families_code_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_families
    ADD CONSTRAINT product_families_code_key UNIQUE (code);


--
-- Name: product_families product_families_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_families
    ADD CONSTRAINT product_families_pkey PRIMARY KEY (id);


--
-- Name: product_field_overrides product_field_overrides_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_field_overrides
    ADD CONSTRAINT product_field_overrides_pkey PRIMARY KEY (product_id, field_key);


--
-- Name: product_identifiers product_identifiers_identifier_type_identifier_value_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_identifiers
    ADD CONSTRAINT product_identifiers_identifier_type_identifier_value_key UNIQUE (identifier_type, identifier_value);


--
-- Name: product_identifiers product_identifiers_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_identifiers
    ADD CONSTRAINT product_identifiers_pkey PRIMARY KEY (id);


--
-- Name: product_images product_images_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_images
    ADD CONSTRAINT product_images_pkey PRIMARY KEY (id);


--
-- Name: product_sources product_sources_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_sources
    ADD CONSTRAINT product_sources_pkey PRIMARY KEY (id);


--
-- Name: product_sources product_sources_source_type_source_key_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_sources
    ADD CONSTRAINT product_sources_source_type_source_key_key UNIQUE (source_type, source_key);


--
-- Name: products products_code_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.products
    ADD CONSTRAINT products_code_key UNIQUE (code);


--
-- Name: products products_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.products
    ADD CONSTRAINT products_pkey PRIMARY KEY (id);


--
-- Name: stock_movements stock_movements_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.stock_movements
    ADD CONSTRAINT stock_movements_pkey PRIMARY KEY (id);


--
-- Name: sync_conflicts sync_conflicts_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.sync_conflicts
    ADD CONSTRAINT sync_conflicts_pkey PRIMARY KEY (id);


--
-- Name: sync_outbox sync_outbox_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.sync_outbox
    ADD CONSTRAINT sync_outbox_pkey PRIMARY KEY (id);


--
-- Name: unit_events unit_events_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.unit_events
    ADD CONSTRAINT unit_events_pkey PRIMARY KEY (id);


--
-- Name: warranty_policies warranty_policies_code_key; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.warranty_policies
    ADD CONSTRAINT warranty_policies_code_key UNIQUE (code);


--
-- Name: warranty_policies warranty_policies_pkey; Type: CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.warranty_policies
    ADD CONSTRAINT warranty_policies_pkey PRIMARY KEY (id);


--
-- Name: brands brands_brand_key_key; Type: CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.brands
    ADD CONSTRAINT brands_brand_key_key UNIQUE (brand_key);


--
-- Name: brands brands_pkey; Type: CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.brands
    ADD CONSTRAINT brands_pkey PRIMARY KEY (brand_id);


--
-- Name: import_batches import_batches_payload_sha256_key; Type: CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.import_batches
    ADD CONSTRAINT import_batches_payload_sha256_key UNIQUE (payload_sha256);


--
-- Name: import_batches import_batches_pkey; Type: CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.import_batches
    ADD CONSTRAINT import_batches_pkey PRIMARY KEY (batch_id);


--
-- Name: legacy_map legacy_map_legacy_model_id_key; Type: CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.legacy_map
    ADD CONSTRAINT legacy_map_legacy_model_id_key UNIQUE (legacy_model_id);


--
-- Name: legacy_map legacy_map_pkey; Type: CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.legacy_map
    ADD CONSTRAINT legacy_map_pkey PRIMARY KEY (legacy_id);


--
-- Name: models models_brand_id_model_key_key; Type: CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.models
    ADD CONSTRAINT models_brand_id_model_key_key UNIQUE (brand_id, model_key);


--
-- Name: models models_pkey; Type: CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.models
    ADD CONSTRAINT models_pkey PRIMARY KEY (model_id);


--
-- Name: technical_codes technical_codes_model_id_code_literal_region_key; Type: CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.technical_codes
    ADD CONSTRAINT technical_codes_model_id_code_literal_region_key UNIQUE (model_id, code_literal, region);


--
-- Name: technical_codes technical_codes_pkey; Type: CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.technical_codes
    ADD CONSTRAINT technical_codes_pkey PRIMARY KEY (code_id);


--
-- Name: ap_contacts ap_contacts_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.ap_contacts
    ADD CONSTRAINT ap_contacts_pkey PRIMARY KEY (id);


--
-- Name: ap_contacts ap_contacts_source_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.ap_contacts
    ADD CONSTRAINT ap_contacts_source_key UNIQUE (source);


--
-- Name: ap_delivery ap_delivery_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.ap_delivery
    ADD CONSTRAINT ap_delivery_pkey PRIMARY KEY (id);


--
-- Name: ap_history ap_history_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.ap_history
    ADD CONSTRAINT ap_history_pkey PRIMARY KEY (id);


--
-- Name: attendance_messages attendance_messages_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.attendance_messages
    ADD CONSTRAINT attendance_messages_pkey PRIMARY KEY (id);


--
-- Name: attendance_messages attendance_messages_source_key_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.attendance_messages
    ADD CONSTRAINT attendance_messages_source_key_key UNIQUE (source_key);


--
-- Name: attendance_settings attendance_settings_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.attendance_settings
    ADD CONSTRAINT attendance_settings_pkey PRIMARY KEY (setting_key);


--
-- Name: attendances attendances_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.attendances
    ADD CONSTRAINT attendances_pkey PRIMARY KEY (id);


--
-- Name: audit_log audit_log_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.audit_log
    ADD CONSTRAINT audit_log_pkey PRIMARY KEY (id);


--
-- Name: bot_ai_providers bot_ai_providers_name_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_ai_providers
    ADD CONSTRAINT bot_ai_providers_name_key UNIQUE (name);


--
-- Name: bot_ai_providers bot_ai_providers_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_ai_providers
    ADD CONSTRAINT bot_ai_providers_pkey PRIMARY KEY (id);


--
-- Name: bot_association_types bot_association_types_code_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_association_types
    ADD CONSTRAINT bot_association_types_code_key UNIQUE (code);


--
-- Name: bot_association_types bot_association_types_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_association_types
    ADD CONSTRAINT bot_association_types_pkey PRIMARY KEY (id);


--
-- Name: bot_behavior_rules bot_behavior_rules_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_behavior_rules
    ADD CONSTRAINT bot_behavior_rules_pkey PRIMARY KEY (id);


--
-- Name: bot_dictionary_releases bot_dictionary_releases_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_dictionary_releases
    ADD CONSTRAINT bot_dictionary_releases_pkey PRIMARY KEY (id);


--
-- Name: bot_dictionary_releases bot_dictionary_releases_version_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_dictionary_releases
    ADD CONSTRAINT bot_dictionary_releases_version_key UNIQUE (version);


--
-- Name: bot_dictionary_terms bot_dictionary_terms_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_dictionary_terms
    ADD CONSTRAINT bot_dictionary_terms_pkey PRIMARY KEY (id);


--
-- Name: bot_fallback_state bot_fallback_state_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_fallback_state
    ADD CONSTRAINT bot_fallback_state_pkey PRIMARY KEY (session, chat_id);


--
-- Name: bot_human_pauses bot_human_pauses_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_human_pauses
    ADD CONSTRAINT bot_human_pauses_pkey PRIMARY KEY (session, chat_id);


--
-- Name: bot_ignored_terms bot_ignored_terms_normalized_term_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_ignored_terms
    ADD CONSTRAINT bot_ignored_terms_normalized_term_key UNIQUE (normalized_term);


--
-- Name: bot_ignored_terms bot_ignored_terms_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_ignored_terms
    ADD CONSTRAINT bot_ignored_terms_pkey PRIMARY KEY (id);


--
-- Name: bot_interpretation_events bot_interpretation_events_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_interpretation_events
    ADD CONSTRAINT bot_interpretation_events_pkey PRIMARY KEY (id);


--
-- Name: bot_learning_cases bot_learning_cases_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_learning_cases
    ADD CONSTRAINT bot_learning_cases_pkey PRIMARY KEY (id);


--
-- Name: bot_learning_cases bot_learning_cases_store_id_fingerprint_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_learning_cases
    ADD CONSTRAINT bot_learning_cases_store_id_fingerprint_key UNIQUE (store_id, fingerprint);


--
-- Name: bot_learning_settings bot_learning_settings_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_learning_settings
    ADD CONSTRAINT bot_learning_settings_pkey PRIMARY KEY (singleton);


--
-- Name: bot_order_quarantine bot_order_quarantine_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_order_quarantine
    ADD CONSTRAINT bot_order_quarantine_pkey PRIMARY KEY (id);


--
-- Name: chat_controls chat_controls_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.chat_controls
    ADD CONSTRAINT chat_controls_pkey PRIMARY KEY (session, chat_id);


--
-- Name: client_commercial_profiles client_commercial_profiles_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.client_commercial_profiles
    ADD CONSTRAINT client_commercial_profiles_pkey PRIMARY KEY (client_id);


--
-- Name: client_identities client_identities_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.client_identities
    ADD CONSTRAINT client_identities_pkey PRIMARY KEY (id);


--
-- Name: clients clients_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.clients
    ADD CONSTRAINT clients_pkey PRIMARY KEY (id);


--
-- Name: collaborator_devices collaborator_devices_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_devices
    ADD CONSTRAINT collaborator_devices_pkey PRIMARY KEY (device_id);


--
-- Name: collaborator_functions collaborator_functions_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_functions
    ADD CONSTRAINT collaborator_functions_pkey PRIMARY KEY (collaborator_id, function_key);


--
-- Name: collaborator_logins collaborator_logins_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_logins
    ADD CONSTRAINT collaborator_logins_pkey PRIMARY KEY (collaborator_id);


--
-- Name: collaborator_permissions collaborator_permissions_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_permissions
    ADD CONSTRAINT collaborator_permissions_pkey PRIMARY KEY (collaborator_id, permission_key);


--
-- Name: collaborator_presence_events collaborator_presence_events_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_presence_events
    ADD CONSTRAINT collaborator_presence_events_pkey PRIMARY KEY (id);


--
-- Name: collaborator_presence collaborator_presence_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_presence
    ADD CONSTRAINT collaborator_presence_pkey PRIMARY KEY (collaborator_id);


--
-- Name: collaborator_sessions collaborator_sessions_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_sessions
    ADD CONSTRAINT collaborator_sessions_pkey PRIMARY KEY (collaborator_id, session);


--
-- Name: device_pair_tokens device_pair_tokens_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.device_pair_tokens
    ADD CONSTRAINT device_pair_tokens_pkey PRIMARY KEY (id);


--
-- Name: device_pair_tokens device_pair_tokens_token_hash_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.device_pair_tokens
    ADD CONSTRAINT device_pair_tokens_token_hash_key UNIQUE (token_hash);


--
-- Name: function_definitions function_definitions_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.function_definitions
    ADD CONSTRAINT function_definitions_pkey PRIMARY KEY (function_key);


--
-- Name: function_permissions function_permissions_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.function_permissions
    ADD CONSTRAINT function_permissions_pkey PRIMARY KEY (function_key, permission_key);


--
-- Name: group_settings group_settings_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.group_settings
    ADD CONSTRAINT group_settings_pkey PRIMARY KEY (setting_key);


--
-- Name: help_catalog help_catalog_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.help_catalog
    ADD CONSTRAINT help_catalog_pkey PRIMARY KEY (help_key);


--
-- Name: help_pending_events help_pending_events_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.help_pending_events
    ADD CONSTRAINT help_pending_events_pkey PRIMARY KEY (id);


--
-- Name: help_pendings help_pendings_help_code_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.help_pendings
    ADD CONSTRAINT help_pendings_help_code_key UNIQUE (help_code);


--
-- Name: help_pendings help_pendings_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.help_pendings
    ADD CONSTRAINT help_pendings_pkey PRIMARY KEY (id);


--
-- Name: help_settings help_settings_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.help_settings
    ADD CONSTRAINT help_settings_pkey PRIMARY KEY (setting_key);


--
-- Name: human_bridge_dedup human_bridge_dedup_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.human_bridge_dedup
    ADD CONSTRAINT human_bridge_dedup_pkey PRIMARY KEY (source_key);


--
-- Name: identity_event_dedup identity_event_dedup_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.identity_event_dedup
    ADD CONSTRAINT identity_event_dedup_pkey PRIMARY KEY (event_key);


--
-- Name: internal_numbers internal_numbers_phone_e164_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.internal_numbers
    ADD CONSTRAINT internal_numbers_phone_e164_key UNIQUE (phone_e164);


--
-- Name: internal_numbers internal_numbers_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.internal_numbers
    ADD CONSTRAINT internal_numbers_pkey PRIMARY KEY (id);


--
-- Name: internal_settings internal_settings_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.internal_settings
    ADD CONSTRAINT internal_settings_pkey PRIMARY KEY (setting_key);


--
-- Name: module_registry module_registry_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.module_registry
    ADD CONSTRAINT module_registry_pkey PRIMARY KEY (module_key);


--
-- Name: module_registry module_registry_route_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.module_registry
    ADD CONSTRAINT module_registry_route_key UNIQUE (route);


--
-- Name: operational_groups operational_groups_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.operational_groups
    ADD CONSTRAINT operational_groups_pkey PRIMARY KEY (id);


--
-- Name: operational_groups ops_group_route_unique; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.operational_groups
    ADD CONSTRAINT ops_group_route_unique UNIQUE (purpose_code, group_chat_id, sending_session);


--
-- Name: client_identities ops_identity_session_chat_unique; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.client_identities
    ADD CONSTRAINT ops_identity_session_chat_unique UNIQUE (session, chat_id);


--
-- Name: permission_definitions permission_definitions_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.permission_definitions
    ADD CONSTRAINT permission_definitions_pkey PRIMARY KEY (permission_key);


--
-- Name: platform_users platform_users_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.platform_users
    ADD CONSTRAINT platform_users_pkey PRIMARY KEY (id);


--
-- Name: product_lines product_lines_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.product_lines
    ADD CONSTRAINT product_lines_pkey PRIMARY KEY (line_key);


--
-- Name: schema_version schema_version_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.schema_version
    ADD CONSTRAINT schema_version_pkey PRIMARY KEY (id);


--
-- Name: schema_version schema_version_version_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.schema_version
    ADD CONSTRAINT schema_version_version_key UNIQUE (version);


--
-- Name: settings settings_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.settings
    ADD CONSTRAINT settings_pkey PRIMARY KEY (setting_key);


--
-- Name: bot_behavior_rules uq_bot_behavior_rules_intent; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_behavior_rules
    ADD CONSTRAINT uq_bot_behavior_rules_intent UNIQUE (intent);


--
-- Name: user_preferences user_preferences_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.user_preferences
    ADD CONSTRAINT user_preferences_pkey PRIMARY KEY (principal_key, preference_key);


--
-- Name: workstation_sessions workstation_sessions_pkey; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.workstation_sessions
    ADD CONSTRAINT workstation_sessions_pkey PRIMARY KEY (id);


--
-- Name: workstation_sessions workstation_sessions_token_hash_key; Type: CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.workstation_sessions
    ADD CONSTRAINT workstation_sessions_token_hash_key UNIQUE (token_hash);


--
-- Name: app_settings app_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.app_settings
    ADD CONSTRAINT app_settings_pkey PRIMARY KEY (chave);


--
-- Name: attribute_definitions attribute_definitions_chave_categoria_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attribute_definitions
    ADD CONSTRAINT attribute_definitions_chave_categoria_id_key UNIQUE (chave, categoria_id);


--
-- Name: attribute_definitions attribute_definitions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attribute_definitions
    ADD CONSTRAINT attribute_definitions_pkey PRIMARY KEY (id);


--
-- Name: audit_events audit_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_pkey PRIMARY KEY (id);


--
-- Name: bot_catalog_visibility_rules bot_catalog_visibility_rules_dimension_ref_id_mode_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bot_catalog_visibility_rules
    ADD CONSTRAINT bot_catalog_visibility_rules_dimension_ref_id_mode_key UNIQUE (dimension, ref_id, mode);


--
-- Name: bot_catalog_visibility_rules bot_catalog_visibility_rules_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bot_catalog_visibility_rules
    ADD CONSTRAINT bot_catalog_visibility_rules_pkey PRIMARY KEY (id);


--
-- Name: bot_fallback_audit bot_fallback_audit_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bot_fallback_audit
    ADD CONSTRAINT bot_fallback_audit_pkey PRIMARY KEY (id);


--
-- Name: bot_keyword_rules bot_keyword_rules_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bot_keyword_rules
    ADD CONSTRAINT bot_keyword_rules_pkey PRIMARY KEY (id);


--
-- Name: bot_model_code_brands bot_model_code_brands_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bot_model_code_brands
    ADD CONSTRAINT bot_model_code_brands_pkey PRIMARY KEY (id);


--
-- Name: bot_order_message_events bot_order_message_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bot_order_message_events
    ADD CONSTRAINT bot_order_message_events_pkey PRIMARY KEY (session, message_id);


--
-- Name: bot_product_aliases bot_product_aliases_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bot_product_aliases
    ADD CONSTRAINT bot_product_aliases_pkey PRIMARY KEY (id);


--
-- Name: bot_product_aliases bot_product_aliases_product_id_normalized_alias_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bot_product_aliases
    ADD CONSTRAINT bot_product_aliases_product_id_normalized_alias_key UNIQUE (product_id, normalized_alias);


--
-- Name: brands brands_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.brands
    ADD CONSTRAINT brands_name_key UNIQUE (name);


--
-- Name: brands brands_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.brands
    ADD CONSTRAINT brands_pkey PRIMARY KEY (id);


--
-- Name: cases cases_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cases
    ADD CONSTRAINT cases_code_key UNIQUE (code);


--
-- Name: cases cases_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cases
    ADD CONSTRAINT cases_pkey PRIMARY KEY (id);


--
-- Name: catalogo_sync_auditoria_20261203_18 catalogo_sync_auditoria_20261203_18_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.catalogo_sync_auditoria_20261203_18
    ADD CONSTRAINT catalogo_sync_auditoria_20261203_18_pkey PRIMARY KEY (product_id);


--
-- Name: catalogo_sync_auditoria_20261203_18 catalogo_sync_auditoria_20261203_18_product_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.catalogo_sync_auditoria_20261203_18
    ADD CONSTRAINT catalogo_sync_auditoria_20261203_18_product_code_key UNIQUE (product_code);


--
-- Name: catalogo_sync_auditoria_20261203_23 catalogo_sync_auditoria_20261203_23_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.catalogo_sync_auditoria_20261203_23
    ADD CONSTRAINT catalogo_sync_auditoria_20261203_23_pkey PRIMARY KEY (product_id);


--
-- Name: catalogo_sync_auditoria_20261203_23 catalogo_sync_auditoria_20261203_23_product_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.catalogo_sync_auditoria_20261203_23
    ADD CONSTRAINT catalogo_sync_auditoria_20261203_23_product_code_key UNIQUE (product_code);


--
-- Name: catalogo_sync_auditoria_20261203_52 catalogo_sync_auditoria_20261203_52_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.catalogo_sync_auditoria_20261203_52
    ADD CONSTRAINT catalogo_sync_auditoria_20261203_52_pkey PRIMARY KEY (product_id);


--
-- Name: catalogo_sync_auditoria_20261203_52 catalogo_sync_auditoria_20261203_52_product_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.catalogo_sync_auditoria_20261203_52
    ADD CONSTRAINT catalogo_sync_auditoria_20261203_52_product_code_key UNIQUE (product_code);


--
-- Name: catalogo_sync_auditoria_20261203_iphone13_vivid catalogo_sync_auditoria_20261203_iphone13_vivid_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.catalogo_sync_auditoria_20261203_iphone13_vivid
    ADD CONSTRAINT catalogo_sync_auditoria_20261203_iphone13_vivid_pkey PRIMARY KEY (product_id);


--
-- Name: compat_backup_created_device_models_20261124 compat_backup_created_device_models_20261124_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compat_backup_created_device_models_20261124
    ADD CONSTRAINT compat_backup_created_device_models_20261124_pkey PRIMARY KEY (id);


--
-- Name: compat_backup_created_links_20261124 compat_backup_created_links_20261124_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.compat_backup_created_links_20261124
    ADD CONSTRAINT compat_backup_created_links_20261124_pkey PRIMARY KEY (product_id, device_model_id);


--
-- Name: configuracoes_notificacoes configuracoes_notificacoes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.configuracoes_notificacoes
    ADD CONSTRAINT configuracoes_notificacoes_pkey PRIMARY KEY (chave);


--
-- Name: contact_aliases contact_aliases_contact_id_kind_normalized_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.contact_aliases
    ADD CONSTRAINT contact_aliases_contact_id_kind_normalized_key UNIQUE (contact_id, kind, normalized);


--
-- Name: contact_aliases contact_aliases_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.contact_aliases
    ADD CONSTRAINT contact_aliases_pkey PRIMARY KEY (id);


--
-- Name: contacts contacts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.contacts
    ADD CONSTRAINT contacts_pkey PRIMARY KEY (id);


--
-- Name: customer_credit_entries customer_credit_entries_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_credit_entries
    ADD CONSTRAINT customer_credit_entries_pkey PRIMARY KEY (id);


--
-- Name: customer_credit_entries customer_credit_entries_request_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_credit_entries
    ADD CONSTRAINT customer_credit_entries_request_id_key UNIQUE (request_id);


--
-- Name: customer_credit_entries customer_credit_entries_return_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_credit_entries
    ADD CONSTRAINT customer_credit_entries_return_id_key UNIQUE (return_id);


--
-- Name: customer_order_checkouts customer_order_checkouts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_checkouts
    ADD CONSTRAINT customer_order_checkouts_pkey PRIMARY KEY (order_id);


--
-- Name: customer_order_checkouts customer_order_checkouts_wa4_queue_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_checkouts
    ADD CONSTRAINT customer_order_checkouts_wa4_queue_id_key UNIQUE (wa4_queue_id);


--
-- Name: customer_order_events customer_order_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_events
    ADD CONSTRAINT customer_order_events_pkey PRIMARY KEY (id);


--
-- Name: customer_order_items customer_order_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_items
    ADD CONSTRAINT customer_order_items_pkey PRIMARY KEY (id);


--
-- Name: customer_order_number_ledger customer_order_number_ledger_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_number_ledger
    ADD CONSTRAINT customer_order_number_ledger_pkey PRIMARY KEY (order_number);


--
-- Name: customer_order_number_reservations customer_order_number_reservations_order_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_number_reservations
    ADD CONSTRAINT customer_order_number_reservations_order_number_key UNIQUE (order_number);


--
-- Name: customer_order_number_reservations customer_order_number_reservations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_number_reservations
    ADD CONSTRAINT customer_order_number_reservations_pkey PRIMARY KEY (request_idempotency_key);


--
-- Name: customer_order_sellers customer_order_sellers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_sellers
    ADD CONSTRAINT customer_order_sellers_pkey PRIMARY KEY (order_id);


--
-- Name: customer_order_stock_reservations customer_order_stock_reservations_order_item_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_stock_reservations
    ADD CONSTRAINT customer_order_stock_reservations_order_item_id_key UNIQUE (order_item_id);


--
-- Name: customer_order_stock_reservations customer_order_stock_reservations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_stock_reservations
    ADD CONSTRAINT customer_order_stock_reservations_pkey PRIMARY KEY (id);


--
-- Name: customer_orders customer_orders_order_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_orders
    ADD CONSTRAINT customer_orders_order_number_key UNIQUE (order_number);


--
-- Name: customer_orders customer_orders_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_orders
    ADD CONSTRAINT customer_orders_pkey PRIMARY KEY (id);


--
-- Name: customer_return_events customer_return_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_return_events
    ADD CONSTRAINT customer_return_events_pkey PRIMARY KEY (id);


--
-- Name: customer_return_refund_vouchers customer_return_refund_vouchers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_return_refund_vouchers
    ADD CONSTRAINT customer_return_refund_vouchers_pkey PRIMARY KEY (id);


--
-- Name: customer_return_refund_vouchers customer_return_refund_vouchers_voucher_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_return_refund_vouchers
    ADD CONSTRAINT customer_return_refund_vouchers_voucher_number_key UNIQUE (voucher_number);


--
-- Name: customer_return_sellers customer_return_sellers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_return_sellers
    ADD CONSTRAINT customer_return_sellers_pkey PRIMARY KEY (return_id);


--
-- Name: customer_returns customer_returns_credit_request_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_returns
    ADD CONSTRAINT customer_returns_credit_request_id_key UNIQUE (credit_request_id);


--
-- Name: customer_returns customer_returns_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_returns
    ADD CONSTRAINT customer_returns_pkey PRIMARY KEY (id);


--
-- Name: customer_returns customer_returns_return_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_returns
    ADD CONSTRAINT customer_returns_return_number_key UNIQUE (return_number);


--
-- Name: device_model_aliases device_model_aliases_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.device_model_aliases
    ADD CONSTRAINT device_model_aliases_pkey PRIMARY KEY (device_model_id, normalized_alias);


--
-- Name: device_models device_models_brand_id_normalized_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.device_models
    ADD CONSTRAINT device_models_brand_id_normalized_name_key UNIQUE (brand_id, normalized_name);


--
-- Name: device_models device_models_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.device_models
    ADD CONSTRAINT device_models_pkey PRIMARY KEY (id);


--
-- Name: interactions interactions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.interactions
    ADD CONSTRAINT interactions_pkey PRIMARY KEY (id);


--
-- Name: intervencoes intervencoes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.intervencoes
    ADD CONSTRAINT intervencoes_pkey PRIMARY KEY (id);


--
-- Name: manufacturers manufacturers_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.manufacturers
    ADD CONSTRAINT manufacturers_name_key UNIQUE (name);


--
-- Name: manufacturers manufacturers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.manufacturers
    ADD CONSTRAINT manufacturers_pkey PRIMARY KEY (id);


--
-- Name: minimum_stock_rule_assignments minimum_stock_rule_assignments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_rule_assignments
    ADD CONSTRAINT minimum_stock_rule_assignments_pkey PRIMARY KEY (product_id);


--
-- Name: minimum_stock_rules minimum_stock_rules_category_id_supplier_id_device_brand_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_rules
    ADD CONSTRAINT minimum_stock_rules_category_id_supplier_id_device_brand_id_key UNIQUE NULLS NOT DISTINCT (category_id, supplier_id, device_brand_id, part_manufacturer_id, quality_level_id);


--
-- Name: minimum_stock_rules minimum_stock_rules_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_rules
    ADD CONSTRAINT minimum_stock_rules_pkey PRIMARY KEY (id);


--
-- Name: order_catalog_category_brand_exclusions order_catalog_category_brand_exclusions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.order_catalog_category_brand_exclusions
    ADD CONSTRAINT order_catalog_category_brand_exclusions_pkey PRIMARY KEY (category_id, brand_id);


--
-- Name: order_catalog_category_brand_policies order_catalog_category_brand_policies_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.order_catalog_category_brand_policies
    ADD CONSTRAINT order_catalog_category_brand_policies_pkey PRIMARY KEY (category_id);


--
-- Name: order_catalog_category_visibility_overrides order_catalog_category_visibility_overrides_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.order_catalog_category_visibility_overrides
    ADD CONSTRAINT order_catalog_category_visibility_overrides_pkey PRIMARY KEY (category_id);


--
-- Name: order_reservation_settings order_reservation_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.order_reservation_settings
    ADD CONSTRAINT order_reservation_settings_pkey PRIMARY KEY (singleton);


--
-- Name: panel_access_levels panel_access_levels_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_access_levels
    ADD CONSTRAINT panel_access_levels_code_key UNIQUE (code);


--
-- Name: panel_access_levels panel_access_levels_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_access_levels
    ADD CONSTRAINT panel_access_levels_pkey PRIMARY KEY (id);


--
-- Name: panel_access_permissions panel_access_permissions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_access_permissions
    ADD CONSTRAINT panel_access_permissions_pkey PRIMARY KEY (access_level_id, permission_key);


--
-- Name: panel_auto_refresh_settings panel_auto_refresh_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_auto_refresh_settings
    ADD CONSTRAINT panel_auto_refresh_settings_pkey PRIMARY KEY (singleton);


--
-- Name: panel_catalog_authority panel_catalog_authority_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_catalog_authority
    ADD CONSTRAINT panel_catalog_authority_pkey PRIMARY KEY (singleton);


--
-- Name: panel_catalog_source_settings panel_catalog_source_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_catalog_source_settings
    ADD CONSTRAINT panel_catalog_source_settings_pkey PRIMARY KEY (singleton);


--
-- Name: panel_collaborator_profiles panel_collaborator_profiles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_collaborator_profiles
    ADD CONSTRAINT panel_collaborator_profiles_pkey PRIMARY KEY (user_id);


--
-- Name: panel_finance_attempts panel_finance_attempts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_finance_attempts
    ADD CONSTRAINT panel_finance_attempts_pkey PRIMARY KEY (principal_digest);


--
-- Name: panel_finance_security panel_finance_security_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_finance_security
    ADD CONSTRAINT panel_finance_security_pkey PRIMARY KEY (singleton);


--
-- Name: panel_finance_unlocks panel_finance_unlocks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_finance_unlocks
    ADD CONSTRAINT panel_finance_unlocks_pkey PRIMARY KEY (token_digest);


--
-- Name: panel_finance_users panel_finance_users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_finance_users
    ADD CONSTRAINT panel_finance_users_pkey PRIMARY KEY (user_id);


--
-- Name: panel_owner_equivalences panel_owner_equivalences_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_owner_equivalences
    ADD CONSTRAINT panel_owner_equivalences_pkey PRIMARY KEY (user_id);


--
-- Name: panel_physical_inventory_settings panel_physical_inventory_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_physical_inventory_settings
    ADD CONSTRAINT panel_physical_inventory_settings_pkey PRIMARY KEY (singleton);


--
-- Name: panel_return_settings panel_return_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_return_settings
    ADD CONSTRAINT panel_return_settings_pkey PRIMARY KEY (singleton);


--
-- Name: panel_sessions panel_sessions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_sessions
    ADD CONSTRAINT panel_sessions_pkey PRIMARY KEY (id);


--
-- Name: panel_sessions panel_sessions_token_digest_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_sessions
    ADD CONSTRAINT panel_sessions_token_digest_key UNIQUE (token_digest);


--
-- Name: panel_statistics_attempts panel_statistics_attempts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_statistics_attempts
    ADD CONSTRAINT panel_statistics_attempts_pkey PRIMARY KEY (principal_digest);


--
-- Name: panel_statistics_security panel_statistics_security_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_statistics_security
    ADD CONSTRAINT panel_statistics_security_pkey PRIMARY KEY (singleton);


--
-- Name: panel_statistics_unlocks panel_statistics_unlocks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_statistics_unlocks
    ADD CONSTRAINT panel_statistics_unlocks_pkey PRIMARY KEY (token_digest);


--
-- Name: panel_user_permissions panel_user_permissions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_user_permissions
    ADD CONSTRAINT panel_user_permissions_pkey PRIMARY KEY (user_id, permission_key);


--
-- Name: panel_user_temporary_permissions panel_user_temporary_permissions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_user_temporary_permissions
    ADD CONSTRAINT panel_user_temporary_permissions_pkey PRIMARY KEY (id);


--
-- Name: panel_users panel_users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_users
    ADD CONSTRAINT panel_users_pkey PRIMARY KEY (id);


--
-- Name: physical_inventory_scans physical_inventory_scans_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.physical_inventory_scans
    ADD CONSTRAINT physical_inventory_scans_pkey PRIMARY KEY (id);


--
-- Name: physical_inventory_session_items physical_inventory_session_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.physical_inventory_session_items
    ADD CONSTRAINT physical_inventory_session_items_pkey PRIMARY KEY (session_id, product_id);


--
-- Name: physical_inventory_sessions physical_inventory_sessions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.physical_inventory_sessions
    ADD CONSTRAINT physical_inventory_sessions_pkey PRIMARY KEY (id);


--
-- Name: physical_inventory_sessions physical_inventory_sessions_session_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.physical_inventory_sessions
    ADD CONSTRAINT physical_inventory_sessions_session_code_key UNIQUE (session_code);


--
-- Name: print_agent_expired_keys print_agent_expired_keys_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_expired_keys
    ADD CONSTRAINT print_agent_expired_keys_pkey PRIMARY KEY (digest);


--
-- Name: print_agent_print_logs print_agent_print_logs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_print_logs
    ADD CONSTRAINT print_agent_print_logs_pkey PRIMARY KEY (id);


--
-- Name: print_agent_print_logs print_agent_print_logs_source_key_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_print_logs
    ADD CONSTRAINT print_agent_print_logs_source_key_key UNIQUE (source_key);


--
-- Name: print_agent_printer_lease print_agent_printer_lease_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_printer_lease
    ADD CONSTRAINT print_agent_printer_lease_pkey PRIMARY KEY (singleton);


--
-- Name: print_agent_queue_events print_agent_queue_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_queue_events
    ADD CONSTRAINT print_agent_queue_events_pkey PRIMARY KEY (id);


--
-- Name: print_agent_queue print_agent_queue_message_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_queue
    ADD CONSTRAINT print_agent_queue_message_id_key UNIQUE (message_id);


--
-- Name: print_agent_queue print_agent_queue_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_queue
    ADD CONSTRAINT print_agent_queue_pkey PRIMARY KEY (id);


--
-- Name: print_agent_receiver_sync_state print_agent_receiver_sync_state_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_receiver_sync_state
    ADD CONSTRAINT print_agent_receiver_sync_state_pkey PRIMARY KEY (sender);


--
-- Name: print_agent_storage_samples print_agent_storage_samples_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_storage_samples
    ADD CONSTRAINT print_agent_storage_samples_pkey PRIMARY KEY (sample_date);


--
-- Name: product_attributes product_attributes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_attributes
    ADD CONSTRAINT product_attributes_pkey PRIMARY KEY (product_id, chave);


--
-- Name: product_categories product_categories_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_categories
    ADD CONSTRAINT product_categories_name_key UNIQUE (name);


--
-- Name: product_categories product_categories_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_categories
    ADD CONSTRAINT product_categories_pkey PRIMARY KEY (id);


--
-- Name: product_category_links product_category_links_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_category_links
    ADD CONSTRAINT product_category_links_pkey PRIMARY KEY (product_id, category_id);


--
-- Name: product_device_models product_device_models_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_device_models
    ADD CONSTRAINT product_device_models_pkey PRIMARY KEY (product_id, device_model_id);


--
-- Name: product_identifiers product_identifiers_normalized_value_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_identifiers
    ADD CONSTRAINT product_identifiers_normalized_value_key UNIQUE (normalized_value);


--
-- Name: product_identifiers product_identifiers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_identifiers
    ADD CONSTRAINT product_identifiers_pkey PRIMARY KEY (id);


--
-- Name: product_management_profiles product_management_profiles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_management_profiles
    ADD CONSTRAINT product_management_profiles_pkey PRIMARY KEY (product_id);


--
-- Name: product_photos product_photos_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_photos
    ADD CONSTRAINT product_photos_pkey PRIMARY KEY (product_id);


--
-- Name: product_relations product_relations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_relations
    ADD CONSTRAINT product_relations_pkey PRIMARY KEY (product_id, related_product_id);


--
-- Name: product_sources product_sources_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_sources
    ADD CONSTRAINT product_sources_pkey PRIMARY KEY (source_name, external_key);


--
-- Name: product_sources product_sources_source_name_product_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_sources
    ADD CONSTRAINT product_sources_source_name_product_id_key UNIQUE (source_name, product_id);


--
-- Name: product_suppliers product_suppliers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_suppliers
    ADD CONSTRAINT product_suppliers_pkey PRIMARY KEY (product_id, supplier_id);


--
-- Name: products products_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_pkey PRIMARY KEY (id);


--
-- Name: products products_sku_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_sku_key UNIQUE (sku);


--
-- Name: produtos produtos_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.produtos
    ADD CONSTRAINT produtos_pkey PRIMARY KEY (id);


--
-- Name: promotional_programs promotional_programs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.promotional_programs
    ADD CONSTRAINT promotional_programs_pkey PRIMARY KEY (id);


--
-- Name: promotional_programs promotional_programs_program_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.promotional_programs
    ADD CONSTRAINT promotional_programs_program_number_key UNIQUE (program_number);


--
-- Name: promotional_sent_log promotional_sent_log_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.promotional_sent_log
    ADD CONSTRAINT promotional_sent_log_pkey PRIMARY KEY (id);


--
-- Name: quality_levels quality_levels_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quality_levels
    ADD CONSTRAINT quality_levels_name_key UNIQUE (name);


--
-- Name: quality_levels quality_levels_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quality_levels
    ADD CONSTRAINT quality_levels_pkey PRIMARY KEY (id);


--
-- Name: quality_suppliers quality_suppliers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quality_suppliers
    ADD CONSTRAINT quality_suppliers_pkey PRIMARY KEY (quality_id, supplier_id);


--
-- Name: replenishment_document_items replenishment_document_items_document_id_product_id_exchang_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_document_items
    ADD CONSTRAINT replenishment_document_items_document_id_product_id_exchang_key UNIQUE (document_id, product_id, exchange_queue_id);


--
-- Name: replenishment_document_items replenishment_document_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_document_items
    ADD CONSTRAINT replenishment_document_items_pkey PRIMARY KEY (id);


--
-- Name: replenishment_documents replenishment_documents_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_documents
    ADD CONSTRAINT replenishment_documents_code_key UNIQUE (code);


--
-- Name: replenishment_documents replenishment_documents_document_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_documents
    ADD CONSTRAINT replenishment_documents_document_number_key UNIQUE (document_number);


--
-- Name: replenishment_documents replenishment_documents_generation_key_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_documents
    ADD CONSTRAINT replenishment_documents_generation_key_key UNIQUE (generation_key);


--
-- Name: replenishment_documents replenishment_documents_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_documents
    ADD CONSTRAINT replenishment_documents_pkey PRIMARY KEY (id);


--
-- Name: replenishment_purchase_offsets replenishment_purchase_offsets_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_purchase_offsets
    ADD CONSTRAINT replenishment_purchase_offsets_pkey PRIMARY KEY (purchase_item_id, exchange_item_id);


--
-- Name: replenishment_receipt_items replenishment_receipt_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_receipt_items
    ADD CONSTRAINT replenishment_receipt_items_pkey PRIMARY KEY (document_item_id);


--
-- Name: sales_quotes sales_quotes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_quotes
    ADD CONSTRAINT sales_quotes_pkey PRIMARY KEY (id);


--
-- Name: sales_quotes sales_quotes_quote_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_quotes
    ADD CONSTRAINT sales_quotes_quote_number_key UNIQUE (quote_number);


--
-- Name: sales_quotes sales_quotes_request_idempotency_key_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_quotes
    ADD CONSTRAINT sales_quotes_request_idempotency_key_key UNIQUE (request_idempotency_key);


--
-- Name: sales_staff sales_staff_collaborator_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_staff
    ADD CONSTRAINT sales_staff_collaborator_id_key UNIQUE (collaborator_id);


--
-- Name: sales_staff sales_staff_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_staff
    ADD CONSTRAINT sales_staff_pkey PRIMARY KEY (id);


--
-- Name: shopping_manual_items shopping_manual_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shopping_manual_items
    ADD CONSTRAINT shopping_manual_items_pkey PRIMARY KEY (id);


--
-- Name: shopping_manual_items shopping_manual_items_supplier_id_product_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shopping_manual_items
    ADD CONSTRAINT shopping_manual_items_supplier_id_product_id_key UNIQUE (supplier_id, product_id);


--
-- Name: shopping_quantity_overrides shopping_quantity_overrides_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shopping_quantity_overrides
    ADD CONSTRAINT shopping_quantity_overrides_pkey PRIMARY KEY (product_id);


--
-- Name: sincronizacoes sincronizacoes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sincronizacoes
    ADD CONSTRAINT sincronizacoes_pkey PRIMARY KEY (id);


--
-- Name: source_records source_records_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.source_records
    ADD CONSTRAINT source_records_pkey PRIMARY KEY (id);


--
-- Name: source_records source_records_source_name_entity_type_external_key_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.source_records
    ADD CONSTRAINT source_records_source_name_entity_type_external_key_key UNIQUE (source_name, entity_type, external_key);


--
-- Name: supplier_exchange_queue supplier_exchange_queue_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_exchange_queue
    ADD CONSTRAINT supplier_exchange_queue_pkey PRIMARY KEY (id);


--
-- Name: supplier_exchange_queue supplier_exchange_queue_queue_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_exchange_queue
    ADD CONSTRAINT supplier_exchange_queue_queue_number_key UNIQUE (queue_number);


--
-- Name: supplier_exchange_queue supplier_exchange_queue_return_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_exchange_queue
    ADD CONSTRAINT supplier_exchange_queue_return_id_key UNIQUE (return_id);


--
-- Name: supplier_screen_refund_items supplier_screen_refund_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_screen_refund_items
    ADD CONSTRAINT supplier_screen_refund_items_pkey PRIMARY KEY (id);


--
-- Name: supplier_screen_refund_items supplier_screen_refund_items_queue_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_screen_refund_items
    ADD CONSTRAINT supplier_screen_refund_items_queue_id_key UNIQUE (queue_id);


--
-- Name: supplier_screen_refund_lists supplier_screen_refund_lists_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_screen_refund_lists
    ADD CONSTRAINT supplier_screen_refund_lists_code_key UNIQUE (code);


--
-- Name: supplier_screen_refund_lists supplier_screen_refund_lists_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_screen_refund_lists
    ADD CONSTRAINT supplier_screen_refund_lists_number_key UNIQUE (number);


--
-- Name: supplier_screen_refund_lists supplier_screen_refund_lists_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_screen_refund_lists
    ADD CONSTRAINT supplier_screen_refund_lists_pkey PRIMARY KEY (id);


--
-- Name: supplier_screen_refund_lists supplier_screen_refund_lists_request_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_screen_refund_lists
    ADD CONSTRAINT supplier_screen_refund_lists_request_id_key UNIQUE (request_id);


--
-- Name: supplier_screen_refund_payments supplier_screen_refund_payments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_screen_refund_payments
    ADD CONSTRAINT supplier_screen_refund_payments_pkey PRIMARY KEY (id);


--
-- Name: supplier_screen_refund_payments supplier_screen_refund_payments_request_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_screen_refund_payments
    ADD CONSTRAINT supplier_screen_refund_payments_request_id_key UNIQUE (request_id);


--
-- Name: suppliers suppliers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.suppliers
    ADD CONSTRAINT suppliers_pkey PRIMARY KEY (id);


--
-- Name: sync_runs sync_runs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sync_runs
    ADD CONSTRAINT sync_runs_pkey PRIMARY KEY (id);


--
-- Name: system_requirements system_requirements_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.system_requirements
    ADD CONSTRAINT system_requirements_pkey PRIMARY KEY (id);


--
-- Name: wa4_activation wa4_activation_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_activation
    ADD CONSTRAINT wa4_activation_pkey PRIMARY KEY (id);


--
-- Name: wa4_activation wa4_activation_sender_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_activation
    ADD CONSTRAINT wa4_activation_sender_key UNIQUE (sender);


--
-- Name: wa4_assistant_messages wa4_assistant_messages_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_assistant_messages
    ADD CONSTRAINT wa4_assistant_messages_pkey PRIMARY KEY (message_id);


--
-- Name: wa4_assistant_outbox wa4_assistant_outbox_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_assistant_outbox
    ADD CONSTRAINT wa4_assistant_outbox_pkey PRIMARY KEY (id);


--
-- Name: wa4_assistant_sessions wa4_assistant_sessions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_assistant_sessions
    ADD CONSTRAINT wa4_assistant_sessions_pkey PRIMARY KEY (id);


--
-- Name: wa4_intake_conversations wa4_intake_conversations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_intake_conversations
    ADD CONSTRAINT wa4_intake_conversations_pkey PRIMARY KEY (id);


--
-- Name: wa4_intake_conversations wa4_intake_conversations_sender_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_intake_conversations
    ADD CONSTRAINT wa4_intake_conversations_sender_key UNIQUE (sender);


--
-- Name: print_agent_queue wa4_order_pair; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_queue
    ADD CONSTRAINT wa4_order_pair UNIQUE (id, order_id);


--
-- Name: wa4_sender_start wa4_sender_start_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_sender_start
    ADD CONSTRAINT wa4_sender_start_pkey PRIMARY KEY (sender);


--
-- Name: warranties warranties_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranties
    ADD CONSTRAINT warranties_pkey PRIMARY KEY (id);


--
-- Name: warranties warranties_warranty_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranties
    ADD CONSTRAINT warranties_warranty_number_key UNIQUE (warranty_number);


--
-- Name: warranty_claim_events warranty_claim_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranty_claim_events
    ADD CONSTRAINT warranty_claim_events_pkey PRIMARY KEY (id);


--
-- Name: warranty_claims warranty_claims_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranty_claims
    ADD CONSTRAINT warranty_claims_pkey PRIMARY KEY (id);


--
-- Name: warranty_claims warranty_claims_request_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranty_claims
    ADD CONSTRAINT warranty_claims_request_number_key UNIQUE (request_number);


--
-- Name: warranty_events warranty_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranty_events
    ADD CONSTRAINT warranty_events_pkey PRIMARY KEY (id);


--
-- Name: purchase_list_items purchase_list_items_pkey; Type: CONSTRAINT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_list_items
    ADD CONSTRAINT purchase_list_items_pkey PRIMARY KEY (id);


--
-- Name: purchase_lists purchase_lists_pkey; Type: CONSTRAINT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_lists
    ADD CONSTRAINT purchase_lists_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_items purchase_order_items_pkey; Type: CONSTRAINT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_order_items
    ADD CONSTRAINT purchase_order_items_pkey PRIMARY KEY (id);


--
-- Name: purchase_orders purchase_orders_pkey; Type: CONSTRAINT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_orders
    ADD CONSTRAINT purchase_orders_pkey PRIMARY KEY (id);


--
-- Name: purchase_orders purchase_orders_purchase_number_key; Type: CONSTRAINT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_orders
    ADD CONSTRAINT purchase_orders_purchase_number_key UNIQUE (purchase_number);


--
-- Name: suppliers suppliers_pkey; Type: CONSTRAINT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.suppliers
    ADD CONSTRAINT suppliers_pkey PRIMARY KEY (id);


--
-- Name: cash_movements cash_movements_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.cash_movements
    ADD CONSTRAINT cash_movements_pkey PRIMARY KEY (id);


--
-- Name: cash_sessions cash_sessions_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.cash_sessions
    ADD CONSTRAINT cash_sessions_pkey PRIMARY KEY (id);


--
-- Name: delivery_methods delivery_methods_code_key; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.delivery_methods
    ADD CONSTRAINT delivery_methods_code_key UNIQUE (code);


--
-- Name: delivery_methods delivery_methods_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.delivery_methods
    ADD CONSTRAINT delivery_methods_pkey PRIMARY KEY (id);


--
-- Name: order_events order_events_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_events
    ADD CONSTRAINT order_events_pkey PRIMARY KEY (id);


--
-- Name: order_item_modifiers order_item_modifiers_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_item_modifiers
    ADD CONSTRAINT order_item_modifiers_pkey PRIMARY KEY (id);


--
-- Name: order_items order_items_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_items
    ADD CONSTRAINT order_items_pkey PRIMARY KEY (id);


--
-- Name: order_operation_details order_operation_details_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_operation_details
    ADD CONSTRAINT order_operation_details_pkey PRIMARY KEY (order_id);


--
-- Name: orders orders_order_number_key; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.orders
    ADD CONSTRAINT orders_order_number_key UNIQUE (order_number);


--
-- Name: orders orders_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.orders
    ADD CONSTRAINT orders_pkey PRIMARY KEY (id);


--
-- Name: payment_cash_details payment_cash_details_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.payment_cash_details
    ADD CONSTRAINT payment_cash_details_pkey PRIMARY KEY (payment_id);


--
-- Name: payments payments_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.payments
    ADD CONSTRAINT payments_pkey PRIMARY KEY (id);


--
-- Name: return_items return_items_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.return_items
    ADD CONSTRAINT return_items_pkey PRIMARY KEY (id);


--
-- Name: returns returns_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.returns
    ADD CONSTRAINT returns_pkey PRIMARY KEY (id);


--
-- Name: returns returns_return_number_key; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.returns
    ADD CONSTRAINT returns_return_number_key UNIQUE (return_number);


--
-- Name: sale_item_units sale_item_units_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sale_item_units
    ADD CONSTRAINT sale_item_units_pkey PRIMARY KEY (sale_item_id, unit_id);


--
-- Name: sale_item_units sale_item_units_unit_id_key; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sale_item_units
    ADD CONSTRAINT sale_item_units_unit_id_key UNIQUE (unit_id);


--
-- Name: sale_items sale_items_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sale_items
    ADD CONSTRAINT sale_items_pkey PRIMARY KEY (id);


--
-- Name: sales sales_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sales
    ADD CONSTRAINT sales_pkey PRIMARY KEY (id);


--
-- Name: sales sales_sale_number_key; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sales
    ADD CONSTRAINT sales_sale_number_key UNIQUE (sale_number);


--
-- Name: warranty_claims warranty_claims_pkey; Type: CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.warranty_claims
    ADD CONSTRAINT warranty_claims_pkey PRIMARY KEY (id);


--
-- Name: battery_model_code_compatibility_code_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX battery_model_code_compatibility_code_idx ON catalog.battery_model_code_compatibility USING btree (battery_code_normalized);


--
-- Name: battery_model_code_compatibility_model_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX battery_model_code_compatibility_model_idx ON catalog.battery_model_code_compatibility USING btree (manufacturer, model_key);


--
-- Name: battery_model_code_compatibility_tech_codes_gin_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX battery_model_code_compatibility_tech_codes_gin_idx ON catalog.battery_model_code_compatibility USING gin (technical_model_codes);


--
-- Name: catalog_device_models_uq; Type: INDEX; Schema: catalog; Owner: -
--

CREATE UNIQUE INDEX catalog_device_models_uq ON catalog.device_models USING btree (COALESCE(brand_id, (0)::bigint), normalized_name);


--
-- Name: catalog_inventory_units_factory_serial_uq; Type: INDEX; Schema: catalog; Owner: -
--

CREATE UNIQUE INDEX catalog_inventory_units_factory_serial_uq ON catalog.inventory_units USING btree (factory_serial) WHERE (factory_serial IS NOT NULL);


--
-- Name: catalog_product_sources_product_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX catalog_product_sources_product_idx ON catalog.product_sources USING btree (product_id, source_type);


--
-- Name: catalog_products_brand_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX catalog_products_brand_idx ON catalog.products USING btree (brand_id, active);


--
-- Name: catalog_products_category_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX catalog_products_category_idx ON catalog.products USING btree (category_id, active);


--
-- Name: catalog_products_family_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX catalog_products_family_idx ON catalog.products USING btree (family_id, active);


--
-- Name: catalog_products_model_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX catalog_products_model_idx ON catalog.products USING btree (device_model_id, active);


--
-- Name: catalog_products_name_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX catalog_products_name_idx ON catalog.products USING btree (lower(name));


--
-- Name: catalog_stock_movements_product_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX catalog_stock_movements_product_idx ON catalog.stock_movements USING btree (product_id, occurred_at DESC);


--
-- Name: device_compatibility_group_key_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX device_compatibility_group_key_idx ON catalog.device_compatibility_group USING btree (model_key, frame_type);


--
-- Name: manufacturer_code_lookup_code_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX manufacturer_code_lookup_code_idx ON catalog.manufacturer_code_lookup USING btree (code);


--
-- Name: model_compatibility_inventory_model_keys_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX model_compatibility_inventory_model_keys_idx ON catalog.model_compatibility_inventory USING btree (manufacturer_key_a, model_lookup_key_a, manufacturer_key_b, model_lookup_key_b);


--
-- Name: model_compatibility_inventory_type_status_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX model_compatibility_inventory_type_status_idx ON catalog.model_compatibility_inventory USING btree (part_type, activation_status);


--
-- Name: model_normalization_inventory_lookup_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX model_normalization_inventory_lookup_idx ON catalog.model_normalization_inventory USING btree (manufacturer_key, model_lookup_key);


--
-- Name: model_normalization_inventory_public_model_idx; Type: INDEX; Schema: catalog; Owner: -
--

CREATE INDEX model_normalization_inventory_public_model_idx ON catalog.model_normalization_inventory USING btree (public_device_model_id);


--
-- Name: ap_delivery_contact; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ap_delivery_contact ON ops.ap_delivery USING btree (contact);


--
-- Name: ap_delivery_due; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ap_delivery_due ON ops.ap_delivery USING btree (next_check) WHERE ((delivered IS NULL) AND (message_id IS NOT NULL));


--
-- Name: ap_history_time; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ap_history_time ON ops.ap_history USING btree (occurred);


--
-- Name: bot_ai_providers_enabled_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX bot_ai_providers_enabled_idx ON ops.bot_ai_providers USING btree (enabled, is_default, updated_at DESC);


--
-- Name: bot_ai_providers_kind_enabled_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX bot_ai_providers_kind_enabled_idx ON ops.bot_ai_providers USING btree (provider_kind, enabled, updated_at DESC);


--
-- Name: bot_dictionary_search_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX bot_dictionary_search_idx ON ops.bot_dictionary_terms USING btree (kind, variant_value, canonical_value);


--
-- Name: bot_dictionary_single_published; Type: INDEX; Schema: ops; Owner: -
--

CREATE UNIQUE INDEX bot_dictionary_single_published ON ops.bot_dictionary_releases USING btree (status) WHERE (status = 'PUBLISHED'::text);


--
-- Name: bot_fallback_state_active_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX bot_fallback_state_active_idx ON ops.bot_fallback_state USING btree (session, chat_id) WHERE (active = true);


--
-- Name: bot_ignored_terms_active_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX bot_ignored_terms_active_idx ON ops.bot_ignored_terms USING btree (active, term);


--
-- Name: bot_interpretation_message_unique; Type: INDEX; Schema: ops; Owner: -
--

CREATE UNIQUE INDEX bot_interpretation_message_unique ON ops.bot_interpretation_events USING btree (session, message_id) WHERE (message_id IS NOT NULL);


--
-- Name: bot_interpretation_retention_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX bot_interpretation_retention_idx ON ops.bot_interpretation_events USING btree (occurred_at);


--
-- Name: bot_learning_queue_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX bot_learning_queue_idx ON ops.bot_learning_cases USING btree (status, occurrence_count DESC, last_seen_at DESC);


--
-- Name: bot_learning_session_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX bot_learning_session_idx ON ops.bot_learning_cases USING btree (sample_session, last_seen_at DESC);


--
-- Name: client_commercial_profiles_cnpj_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX client_commercial_profiles_cnpj_idx ON ops.client_commercial_profiles USING btree (cnpj) WHERE ((cnpj IS NOT NULL) AND (cnpj <> ''::text));


--
-- Name: client_commercial_profiles_cpf_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX client_commercial_profiles_cpf_idx ON ops.client_commercial_profiles USING btree (cpf) WHERE ((cpf IS NOT NULL) AND (cpf <> ''::text));


--
-- Name: idx_attendance_human_reply_gate; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX idx_attendance_human_reply_gate ON ops.attendance_messages USING btree (attendance_id, direction, message_kind, occurred_at);


--
-- Name: idx_bot_order_quarantine_fingerprint; Type: INDEX; Schema: ops; Owner: -
--

CREATE UNIQUE INDEX idx_bot_order_quarantine_fingerprint ON ops.bot_order_quarantine USING btree (fingerprint) WHERE (fingerprint IS NOT NULL);


--
-- Name: idx_bot_order_quarantine_session; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX idx_bot_order_quarantine_session ON ops.bot_order_quarantine USING btree (session_id, updated_at DESC);


--
-- Name: idx_bot_order_quarantine_status; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX idx_bot_order_quarantine_status ON ops.bot_order_quarantine USING btree (status, updated_at DESC);


--
-- Name: ix_bot_behavior_rules_active_priority; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ix_bot_behavior_rules_active_priority ON ops.bot_behavior_rules USING btree (active, priority, id);


--
-- Name: ix_bot_dictionary_terms_metadata; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ix_bot_dictionary_terms_metadata ON ops.bot_dictionary_terms USING gin (metadata);


--
-- Name: ix_bot_dictionary_terms_release_active; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ix_bot_dictionary_terms_release_active ON ops.bot_dictionary_terms USING btree (release_id, active, priority, id DESC);


--
-- Name: ix_bot_dictionary_terms_variant; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ix_bot_dictionary_terms_variant ON ops.bot_dictionary_terms USING btree (variant_value);


--
-- Name: ops_attendance_channel_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_attendance_channel_idx ON ops.attendances USING btree (session, chat_id, last_activity_at DESC);


--
-- Name: ops_attendance_client_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_attendance_client_idx ON ops.attendances USING btree (client_id, last_activity_at DESC);


--
-- Name: ops_attendance_messages_time_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_attendance_messages_time_idx ON ops.attendance_messages USING btree (attendance_id, occurred_at);


--
-- Name: ops_attendance_state_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_attendance_state_idx ON ops.attendances USING btree (current_state, last_activity_at DESC);


--
-- Name: ops_chat_controls_assigned_ix; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_chat_controls_assigned_ix ON ops.chat_controls USING btree (assigned_collaborator_id, updated_at DESC);


--
-- Name: ops_clients_phone_unique; Type: INDEX; Schema: ops; Owner: -
--

CREATE UNIQUE INDEX ops_clients_phone_unique ON ops.clients USING btree (phone_e164) WHERE (phone_e164 IS NOT NULL);


--
-- Name: ops_collaborator_devices_collab_ix; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_collaborator_devices_collab_ix ON ops.collaborator_devices USING btree (collaborator_id, last_seen_at DESC);


--
-- Name: ops_collaborator_logins_username_uq; Type: INDEX; Schema: ops; Owner: -
--

CREATE UNIQUE INDEX ops_collaborator_logins_username_uq ON ops.collaborator_logins USING btree (lower(username));


--
-- Name: ops_collaborator_sessions_session_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_collaborator_sessions_session_idx ON ops.collaborator_sessions USING btree (session, collaborator_id);


--
-- Name: ops_device_pair_expiry_ix; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_device_pair_expiry_ix ON ops.device_pair_tokens USING btree (expires_at);


--
-- Name: ops_help_alert_due_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_help_alert_due_idx ON ops.help_pendings USING btree (alert_due_at, id) WHERE ((status = 'OPEN'::text) AND (help_sent_at IS NULL));


--
-- Name: ops_help_attendance_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_help_attendance_idx ON ops.help_pendings USING btree (attendance_id, created_at DESC);


--
-- Name: ops_help_events_pending_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_help_events_pending_idx ON ops.help_pending_events USING btree (pending_id, created_at);


--
-- Name: ops_help_human_mode_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_help_human_mode_idx ON ops.help_pendings USING btree (session, chat_id, updated_at DESC) WHERE ((status = 'IN_PROGRESS'::text) AND (human_mode = true));


--
-- Name: ops_help_open_request_unique; Type: INDEX; Schema: ops; Owner: -
--

CREATE UNIQUE INDEX ops_help_open_request_unique ON ops.help_pendings USING btree (attendance_id, request_fingerprint) WHERE (status = ANY (ARRAY['OPEN'::text, 'IN_PROGRESS'::text]));


--
-- Name: ops_help_status_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_help_status_idx ON ops.help_pendings USING btree (status, created_at DESC);


--
-- Name: ops_human_bridge_dedup_created_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_human_bridge_dedup_created_idx ON ops.human_bridge_dedup USING btree (created_at);


--
-- Name: ops_identity_client_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_identity_client_idx ON ops.client_identities USING btree (client_id);


--
-- Name: ops_identity_dedup_time_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_identity_dedup_time_idx ON ops.identity_event_dedup USING btree (captured_at);


--
-- Name: ops_identity_last_seen_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_identity_last_seen_idx ON ops.client_identities USING btree (last_seen_at DESC);


--
-- Name: ops_internal_username_lower_uq; Type: INDEX; Schema: ops; Owner: -
--

CREATE UNIQUE INDEX ops_internal_username_lower_uq ON ops.internal_numbers USING btree (lower(username)) WHERE (username IS NOT NULL);


--
-- Name: ops_operational_groups_primary_unique; Type: INDEX; Schema: ops; Owner: -
--

CREATE UNIQUE INDEX ops_operational_groups_primary_unique ON ops.operational_groups USING btree (purpose_code) WHERE ((enabled = true) AND (is_primary = true));


--
-- Name: ops_operational_groups_purpose_idx; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_operational_groups_purpose_idx ON ops.operational_groups USING btree (purpose_code, enabled, priority);


--
-- Name: ops_platform_users_username_uq; Type: INDEX; Schema: ops; Owner: -
--

CREATE UNIQUE INDEX ops_platform_users_username_uq ON ops.platform_users USING btree (lower(username));


--
-- Name: ops_presence_events_collab_time_ix; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_presence_events_collab_time_ix ON ops.collaborator_presence_events USING btree (collaborator_id, occurred_at DESC);


--
-- Name: ops_workstation_one_active_user_uq; Type: INDEX; Schema: ops; Owner: -
--

CREATE UNIQUE INDEX ops_workstation_one_active_user_uq ON ops.workstation_sessions USING btree (workstation_id) WHERE (ended_at IS NULL);


--
-- Name: ops_workstation_sessions_collaborator_ix; Type: INDEX; Schema: ops; Owner: -
--

CREATE INDEX ops_workstation_sessions_collaborator_ix ON ops.workstation_sessions USING btree (collaborator_id, started_at DESC);


--
-- Name: bot_fallback_audit_occurred_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX bot_fallback_audit_occurred_idx ON public.bot_fallback_audit USING btree (occurred_at DESC);


--
-- Name: bot_keyword_rules_tipo_enabled_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX bot_keyword_rules_tipo_enabled_idx ON public.bot_keyword_rules USING btree (tipo, enabled, prioridade);


--
-- Name: bot_model_code_brands_brand_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX bot_model_code_brands_brand_idx ON public.bot_model_code_brands USING btree (lower(btrim(brand)));


--
-- Name: bot_model_code_brands_code_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX bot_model_code_brands_code_key ON public.bot_model_code_brands USING btree (upper(btrim(code)));


--
-- Name: bot_order_message_events_order_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX bot_order_message_events_order_date_idx ON public.bot_order_message_events USING btree (order_id, created_at DESC) WHERE (order_id IS NOT NULL);


--
-- Name: bot_product_aliases_norm_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX bot_product_aliases_norm_idx ON public.bot_product_aliases USING btree (normalized_alias) WHERE active;


--
-- Name: brands_lower_name_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX brands_lower_name_idx ON public.brands USING btree (lower(name));


--
-- Name: cases_contact_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX cases_contact_idx ON public.cases USING btree (contact_id);


--
-- Name: contacts_commercial_name_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX contacts_commercial_name_idx ON public.contacts USING btree (lower(commercial_name)) WHERE (commercial_name IS NOT NULL);


--
-- Name: contacts_customer_code_unique_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX contacts_customer_code_unique_idx ON public.contacts USING btree (customer_code) WHERE (customer_code IS NOT NULL);


--
-- Name: customer_credit_purchase_once; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX customer_credit_purchase_once ON public.customer_credit_entries USING btree (order_id) WHERE (kind = 'compra'::text);


--
-- Name: customer_credit_statement_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_credit_statement_idx ON public.customer_credit_entries USING btree (customer_id, id DESC);


--
-- Name: customer_order_events_order_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_order_events_order_date_idx ON public.customer_order_events USING btree (order_id, created_at DESC);


--
-- Name: customer_order_items_delivered_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_order_items_delivered_idx ON public.customer_order_items USING btree (delivered_at DESC) WHERE (delivered_at IS NOT NULL);


--
-- Name: customer_order_items_order_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_order_items_order_idx ON public.customer_order_items USING btree (order_id, created_at);


--
-- Name: customer_order_items_product_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_order_items_product_idx ON public.customer_order_items USING btree (product_id, created_at DESC) WHERE (product_id IS NOT NULL);


--
-- Name: customer_order_items_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_order_items_status_idx ON public.customer_order_items USING btree (status, created_at DESC);


--
-- Name: customer_order_sellers_seller_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_order_sellers_seller_id ON public.customer_order_sellers USING btree (seller_id);


--
-- Name: customer_order_stock_reservations_expiry_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_order_stock_reservations_expiry_idx ON public.customer_order_stock_reservations USING btree (expires_at, order_id) WHERE (status = 'active'::text);


--
-- Name: customer_order_stock_reservations_order_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_order_stock_reservations_order_idx ON public.customer_order_stock_reservations USING btree (order_id, status);


--
-- Name: customer_order_stock_reservations_product_active_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_order_stock_reservations_product_active_idx ON public.customer_order_stock_reservations USING btree (product_id, expires_at) WHERE (status = 'active'::text);


--
-- Name: customer_orders_customer_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_orders_customer_date_idx ON public.customer_orders USING btree (customer_id, requested_at DESC);


--
-- Name: customer_orders_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_orders_date_idx ON public.customer_orders USING btree (requested_at DESC);


--
-- Name: customer_orders_needed_by_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_orders_needed_by_idx ON public.customer_orders USING btree (needed_by) WHERE (needed_by IS NOT NULL);


--
-- Name: customer_orders_request_idempotency_key_uq; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX customer_orders_request_idempotency_key_uq ON public.customer_orders USING btree (request_idempotency_key) WHERE (request_idempotency_key IS NOT NULL);


--
-- Name: customer_orders_sale_origin_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_orders_sale_origin_idx ON public.customer_orders USING btree (sale_origin, requested_at DESC) WHERE (sale_origin IS NOT NULL);


--
-- Name: customer_orders_status_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_orders_status_date_idx ON public.customer_orders USING btree (status, requested_at DESC);


--
-- Name: customer_return_refund_vouchers_expiry_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_return_refund_vouchers_expiry_idx ON public.customer_return_refund_vouchers USING btree (status, expires_at);


--
-- Name: customer_return_refund_vouchers_one_active_return_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX customer_return_refund_vouchers_one_active_return_idx ON public.customer_return_refund_vouchers USING btree (return_id) WHERE (status <> ALL (ARRAY['cancelado'::text, 'expirado'::text]));


--
-- Name: customer_return_refund_vouchers_return_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_return_refund_vouchers_return_idx ON public.customer_return_refund_vouchers USING btree (return_id, voucher_number DESC);


--
-- Name: customer_return_refund_vouchers_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_return_refund_vouchers_status_idx ON public.customer_return_refund_vouchers USING btree (status, created_at DESC);


--
-- Name: customer_return_sellers_seller_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_return_sellers_seller_id ON public.customer_return_sellers USING btree (seller_id);


--
-- Name: customer_returns_customer_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_returns_customer_date_idx ON public.customer_returns USING btree (customer_id, created_at DESC);


--
-- Name: customer_returns_events_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_returns_events_idx ON public.customer_return_events USING btree (return_id, created_at DESC);


--
-- Name: customer_returns_order_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_returns_order_idx ON public.customer_returns USING btree (order_number_snapshot, created_at DESC);


--
-- Name: customer_returns_status_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_returns_status_date_idx ON public.customer_returns USING btree (status, created_at DESC);


--
-- Name: customer_returns_triage_completed_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_returns_triage_completed_idx ON public.customer_returns USING btree (triage_completed_at DESC) WHERE (triage_completed_at IS NOT NULL);


--
-- Name: customer_returns_warranty_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX customer_returns_warranty_idx ON public.customer_returns USING btree (warranty_id, created_at DESC);


--
-- Name: device_model_aliases_normalized_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX device_model_aliases_normalized_idx ON public.device_model_aliases USING btree (normalized_alias);


--
-- Name: device_models_brand_name_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX device_models_brand_name_idx ON public.device_models USING btree (brand_id, normalized_name);


--
-- Name: device_models_lower_name_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX device_models_lower_name_idx ON public.device_models USING btree (lower(name));


--
-- Name: idx_contact_aliases_contact; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_contact_aliases_contact ON public.contact_aliases USING btree (contact_id);


--
-- Name: idx_contact_aliases_lookup; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_contact_aliases_lookup ON public.contact_aliases USING btree (kind, normalized);


--
-- Name: idx_print_logs_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_print_logs_created_at ON public.print_agent_print_logs USING btree (created_at DESC);


--
-- Name: idx_print_logs_event_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_print_logs_event_type ON public.print_agent_print_logs USING btree (event_type);


--
-- Name: idx_print_logs_order_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_print_logs_order_id ON public.print_agent_print_logs USING btree (order_id);


--
-- Name: idx_print_logs_order_number; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_print_logs_order_number ON public.print_agent_print_logs USING btree (order_number);


--
-- Name: idx_print_logs_printed; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_print_logs_printed ON public.print_agent_print_logs USING btree (printed);


--
-- Name: idx_print_logs_queue_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_print_logs_queue_id ON public.print_agent_print_logs USING btree (queue_id);


--
-- Name: idx_print_logs_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_print_logs_status ON public.print_agent_print_logs USING btree (status);


--
-- Name: idx_produtos_chave_fonte; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX idx_produtos_chave_fonte ON public.produtos USING btree (chave_fonte) WHERE (chave_fonte IS NOT NULL);


--
-- Name: idx_promotional_sent_log_prog_chat_sess; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_promotional_sent_log_prog_chat_sess ON public.promotional_sent_log USING btree (program_id, client_phone, session, sent_at DESC);


--
-- Name: idx_wa4_assistant_messages_sender; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_wa4_assistant_messages_sender ON public.wa4_assistant_messages USING btree (sender, handled_at DESC);


--
-- Name: idx_wa4_assistant_outbox_pending; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_wa4_assistant_outbox_pending ON public.wa4_assistant_outbox USING btree (status, id) WHERE (status = ANY (ARRAY['pending'::text, 'sending'::text]));


--
-- Name: idx_wa4_assistant_sessions_order; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_wa4_assistant_sessions_order ON public.wa4_assistant_sessions USING btree (order_id);


--
-- Name: idx_wa4_assistant_sessions_sender_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_wa4_assistant_sessions_sender_active ON public.wa4_assistant_sessions USING btree (sender, id DESC) WHERE (stage <> ALL (ARRAY['resolved'::text, 'dismissed'::text]));


--
-- Name: interactions_created_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX interactions_created_idx ON public.interactions USING btree (created_at DESC);


--
-- Name: panel_sessions_user_active_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX panel_sessions_user_active_idx ON public.panel_sessions USING btree (user_id, expires_at) WHERE (revoked_at IS NULL);


--
-- Name: panel_user_temporary_permissions_user_expiry; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX panel_user_temporary_permissions_user_expiry ON public.panel_user_temporary_permissions USING btree (user_id, expires_at);


--
-- Name: panel_users_level_active_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX panel_users_level_active_idx ON public.panel_users USING btree (access_level_id, active);


--
-- Name: panel_users_username_ci_unique_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX panel_users_username_ci_unique_idx ON public.panel_users USING btree (lower(btrim(username)));


--
-- Name: physical_inventory_items_product_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX physical_inventory_items_product_idx ON public.physical_inventory_session_items USING btree (product_id, session_id);


--
-- Name: physical_inventory_scans_session_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX physical_inventory_scans_session_idx ON public.physical_inventory_scans USING btree (session_id, scanned_at DESC);


--
-- Name: physical_inventory_sessions_review_queue_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX physical_inventory_sessions_review_queue_idx ON public.physical_inventory_sessions USING btree (status, completed_at DESC) WHERE (status = 'pending_review'::text);


--
-- Name: physical_inventory_sessions_status_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX physical_inventory_sessions_status_date_idx ON public.physical_inventory_sessions USING btree (status, scheduled_for DESC, created_at DESC);


--
-- Name: print_agent_queue_events_order_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX print_agent_queue_events_order_idx ON public.print_agent_queue_events USING btree (order_id, created_at DESC);


--
-- Name: print_agent_queue_events_queue_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX print_agent_queue_events_queue_idx ON public.print_agent_queue_events USING btree (queue_id, created_at DESC);


--
-- Name: print_agent_queue_order_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX print_agent_queue_order_idx ON public.print_agent_queue USING btree (order_id);


--
-- Name: print_agent_queue_received_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX print_agent_queue_received_idx ON public.print_agent_queue USING btree (message_occurred_at DESC, id DESC);


--
-- Name: product_aliases_alias_trgm_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX product_aliases_alias_trgm_idx ON public.device_model_aliases USING gin (lower(alias) public.gin_trgm_ops);


--
-- Name: product_aliases_norm_trgm_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX product_aliases_norm_trgm_idx ON public.device_model_aliases USING gin (regexp_replace(lower(COALESCE(normalized_alias, ''::text)), '[^a-z0-9]'::text, ''::text, 'g'::text) public.gin_trgm_ops);


--
-- Name: product_categories_lower_name_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX product_categories_lower_name_idx ON public.product_categories USING btree (lower(name));


--
-- Name: product_category_links_category_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX product_category_links_category_idx ON public.product_category_links USING btree (category_id);


--
-- Name: product_device_models_model_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX product_device_models_model_idx ON public.product_device_models USING btree (device_model_id);


--
-- Name: product_identifiers_product_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX product_identifiers_product_idx ON public.product_identifiers USING btree (product_id);


--
-- Name: product_relations_related_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX product_relations_related_idx ON public.product_relations USING btree (related_product_id);


--
-- Name: product_suppliers_one_primary_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX product_suppliers_one_primary_idx ON public.product_suppliers USING btree (product_id) WHERE is_primary;


--
-- Name: product_suppliers_supplier_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX product_suppliers_supplier_idx ON public.product_suppliers USING btree (supplier_id, product_id);


--
-- Name: products_barcode_norm_trgm_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX products_barcode_norm_trgm_idx ON public.products USING gin (regexp_replace(lower(COALESCE(barcode, ''::text)), '[^a-z0-9]'::text, ''::text, 'g'::text) public.gin_trgm_ops);


--
-- Name: products_barcode_unique_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX products_barcode_unique_idx ON public.products USING btree (lower(btrim(barcode))) WHERE (NULLIF(btrim(barcode), ''::text) IS NOT NULL);


--
-- Name: products_classe_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX products_classe_idx ON public.products USING btree (classe) WHERE (classe IS NOT NULL);


--
-- Name: products_code_norm_trgm_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX products_code_norm_trgm_idx ON public.products USING gin (regexp_replace(lower(COALESCE(product_code, ''::text)), '[^a-z0-9]'::text, ''::text, 'g'::text) public.gin_trgm_ops);


--
-- Name: products_description_trgm_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX products_description_trgm_idx ON public.products USING gin (lower(description) public.gin_trgm_ops);


--
-- Name: products_name_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX products_name_id_idx ON public.products USING btree (name, id);


--
-- Name: products_name_trgm_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX products_name_trgm_idx ON public.products USING gin (lower(name) public.gin_trgm_ops);


--
-- Name: products_product_code_unique_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX products_product_code_unique_idx ON public.products USING btree (product_code);


--
-- Name: products_sku_norm_trgm_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX products_sku_norm_trgm_idx ON public.products USING gin (regexp_replace(lower(COALESCE(sku, ''::text)), '[^a-z0-9]'::text, ''::text, 'g'::text) public.gin_trgm_ops);


--
-- Name: quality_levels_norm_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX quality_levels_norm_idx ON public.quality_levels USING btree (lower(btrim(name)));


--
-- Name: quality_suppliers_default_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX quality_suppliers_default_idx ON public.quality_suppliers USING btree (quality_id) WHERE is_default;


--
-- Name: quality_suppliers_supplier_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX quality_suppliers_supplier_idx ON public.quality_suppliers USING btree (supplier_id);


--
-- Name: replenishment_document_exchange_uniq; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX replenishment_document_exchange_uniq ON public.replenishment_document_items USING btree (document_id, exchange_queue_id) WHERE (exchange_queue_id IS NOT NULL);


--
-- Name: replenishment_document_purchase_product_uniq; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX replenishment_document_purchase_product_uniq ON public.replenishment_document_items USING btree (document_id, product_id) WHERE (exchange_queue_id IS NULL);


--
-- Name: replenishment_documents_kind_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX replenishment_documents_kind_date_idx ON public.replenishment_documents USING btree (kind, generated_at DESC, document_number DESC);


--
-- Name: sales_quotes_seller_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX sales_quotes_seller_date ON public.sales_quotes USING btree (seller_id, created_at);


--
-- Name: shopping_manual_items_supplier_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX shopping_manual_items_supplier_idx ON public.shopping_manual_items USING btree (supplier_id, active);


--
-- Name: source_records_lookup_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX source_records_lookup_idx ON public.source_records USING btree (source_name, entity_type);


--
-- Name: supplier_exchange_queue_customer_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX supplier_exchange_queue_customer_idx ON public.supplier_exchange_queue USING btree (customer_id, created_at DESC);


--
-- Name: supplier_exchange_queue_supplier_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX supplier_exchange_queue_supplier_status_idx ON public.supplier_exchange_queue USING btree (supplier_id, status, created_at DESC);


--
-- Name: supplier_screen_refund_items_list_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX supplier_screen_refund_items_list_idx ON public.supplier_screen_refund_items USING btree (list_id);


--
-- Name: supplier_screen_refund_payments_list_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX supplier_screen_refund_payments_list_idx ON public.supplier_screen_refund_payments USING btree (list_id);


--
-- Name: suppliers_active_name_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX suppliers_active_name_idx ON public.suppliers USING btree (active, lower(name));


--
-- Name: suppliers_name_normalized_unique_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX suppliers_name_normalized_unique_idx ON public.suppliers USING btree (lower(btrim(name)));


--
-- Name: system_requirements_created_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX system_requirements_created_idx ON public.system_requirements USING btree (created_at DESC, id DESC);


--
-- Name: uq_contacts_wa4_technical_customer; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_contacts_wa4_technical_customer ON public.contacts USING btree (((metadata ->> 'wa4_technical_customer'::text))) WHERE (COALESCE((metadata ->> 'wa4_technical_customer'::text), 'false'::text) = 'true'::text);


--
-- Name: wa4_sender_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX wa4_sender_key ON public.print_agent_queue USING btree (sender, wa4_key_hash) WHERE (wa4_key_hash IS NOT NULL);


--
-- Name: warranties_expiry_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX warranties_expiry_idx ON public.warranties USING btree (expires_at, status);


--
-- Name: warranties_item_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX warranties_item_idx ON public.warranties USING btree (order_item_id);


--
-- Name: warranty_claim_events_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX warranty_claim_events_date_idx ON public.warranty_claim_events USING btree (claim_id, created_at DESC);


--
-- Name: warranty_claims_customer_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX warranty_claims_customer_date_idx ON public.warranty_claims USING btree (customer_id, created_at DESC);


--
-- Name: warranty_claims_item_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX warranty_claims_item_idx ON public.warranty_claims USING btree (order_item_id, created_at DESC);


--
-- Name: warranty_claims_status_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX warranty_claims_status_date_idx ON public.warranty_claims USING btree (status, created_at DESC);


--
-- Name: warranty_claims_supplier_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX warranty_claims_supplier_date_idx ON public.warranty_claims USING btree (supplier_id, purchase_date DESC, created_at DESC);


--
-- Name: warranty_events_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX warranty_events_date_idx ON public.warranty_events USING btree (created_at DESC);


--
-- Name: warranty_events_warranty_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX warranty_events_warranty_date_idx ON public.warranty_events USING btree (warranty_id, created_at DESC);


--
-- Name: purchasing_list_items_product_idx; Type: INDEX; Schema: purchasing; Owner: -
--

CREATE INDEX purchasing_list_items_product_idx ON purchasing.purchase_list_items USING btree (product_id, status);


--
-- Name: order_operation_details_delivery_idx; Type: INDEX; Schema: sales; Owner: -
--

CREATE INDEX order_operation_details_delivery_idx ON sales.order_operation_details USING btree (delivery_method_id);


--
-- Name: sales_return_items_sale_item_idx; Type: INDEX; Schema: sales; Owner: -
--

CREATE INDEX sales_return_items_sale_item_idx ON sales.return_items USING btree (sale_item_id);


--
-- Name: sales_returns_sale_idx; Type: INDEX; Schema: sales; Owner: -
--

CREATE INDEX sales_returns_sale_idx ON sales.returns USING btree (sale_id, opened_at DESC);


--
-- Name: v_clients_summary _RETURN; Type: RULE; Schema: ops; Owner: -
--

CREATE OR REPLACE VIEW ops.v_clients_summary AS
 SELECT c.id,
    c.status,
    c.phone_e164,
    COALESCE(c.registered_name, c.business_name, c.auto_name, 'Sem nome'::text) AS display_name,
    c.registered_name,
    c.business_name,
    c.auto_name,
    c.notes,
    c.first_seen_at,
    c.last_seen_at,
    c.messages_received,
    COALESCE(string_agg(DISTINCT i.session, ', '::text), ''::text) AS sessions,
    max(i.saved_name) AS whatsapp_saved_name,
    max(i.push_name) AS whatsapp_push_name
   FROM (ops.clients c
     LEFT JOIN ops.client_identities i ON ((i.client_id = c.id)))
  GROUP BY c.id;


--
-- Name: manufacturer_code_lookup trg_atual_manufacturer_code_lookup_notify; Type: TRIGGER; Schema: catalog; Owner: -
--

CREATE TRIGGER trg_atual_manufacturer_code_lookup_notify AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE ON catalog.manufacturer_code_lookup FOR EACH STATEMENT EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: model_normalization_inventory trg_atual_model_norm_inventory_notify; Type: TRIGGER; Schema: catalog; Owner: -
--

CREATE TRIGGER trg_atual_model_norm_inventory_notify AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE ON catalog.model_normalization_inventory FOR EACH STATEMENT EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: products trg_catalog_product_row_version; Type: TRIGGER; Schema: catalog; Owner: -
--

CREATE TRIGGER trg_catalog_product_row_version BEFORE UPDATE ON catalog.products FOR EACH ROW EXECUTE FUNCTION catalog.bump_product_row_version();


--
-- Name: battery_model_code_compatibility trg_notify_catalog_changed; Type: TRIGGER; Schema: catalog; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON catalog.battery_model_code_compatibility FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: bot_compat_resolvida trg_notify_catalog_changed; Type: TRIGGER; Schema: catalog; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON catalog.bot_compat_resolvida FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: device_compatibility_added_models trg_notify_catalog_changed; Type: TRIGGER; Schema: catalog; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON catalog.device_compatibility_added_models FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: device_compatibility_group trg_notify_catalog_changed; Type: TRIGGER; Schema: catalog; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON catalog.device_compatibility_group FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: device_models trg_notify_catalog_changed; Type: TRIGGER; Schema: catalog; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON catalog.device_models FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: master_lists_added_device_models_20261124 trg_notify_catalog_changed; Type: TRIGGER; Schema: catalog; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON catalog.master_lists_added_device_models_20261124 FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: model_compatibility_inventory trg_notify_catalog_changed; Type: TRIGGER; Schema: catalog; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON catalog.model_compatibility_inventory FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: bot_human_pauses ap_capture; Type: TRIGGER; Schema: ops; Owner: -
--

CREATE TRIGGER ap_capture AFTER INSERT OR DELETE OR UPDATE ON ops.bot_human_pauses FOR EACH ROW EXECUTE FUNCTION ops.ap_capture();


--
-- Name: chat_controls ap_capture; Type: TRIGGER; Schema: ops; Owner: -
--

CREATE TRIGGER ap_capture AFTER INSERT OR DELETE OR UPDATE ON ops.chat_controls FOR EACH ROW EXECUTE FUNCTION ops.ap_capture();


--
-- Name: help_pendings ap_capture; Type: TRIGGER; Schema: ops; Owner: -
--

CREATE TRIGGER ap_capture AFTER INSERT OR DELETE OR UPDATE ON ops.help_pendings FOR EACH ROW EXECUTE FUNCTION ops.ap_capture();


--
-- Name: attendance_messages trg_bot_fallback_audit; Type: TRIGGER; Schema: ops; Owner: -
--

CREATE TRIGGER trg_bot_fallback_audit AFTER INSERT ON ops.attendance_messages FOR EACH ROW EXECUTE FUNCTION public.fn_bot_fallback_audit();


--
-- Name: bot_keyword_rules bot_keyword_rules_touch_trg; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER bot_keyword_rules_touch_trg BEFORE UPDATE ON public.bot_keyword_rules FOR EACH ROW EXECUTE FUNCTION public.bot_keyword_rules_touch();


--
-- Name: product_identifiers product_identifier_collision_guard; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER product_identifier_collision_guard BEFORE INSERT OR UPDATE OF product_id, identifier_type, code_value, normalized_value ON public.product_identifiers FOR EACH ROW EXECUTE FUNCTION public.guard_product_identifier_collision();


--
-- Name: products products_barcode_identifier_guard; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER products_barcode_identifier_guard BEFORE INSERT OR UPDATE OF barcode ON public.products FOR EACH ROW EXECUTE FUNCTION public.guard_product_barcode_collision();


--
-- Name: products products_search_tags_auto_trg; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER products_search_tags_auto_trg BEFORE INSERT OR UPDATE OF name, category_id, metadata ON public.products FOR EACH ROW EXECUTE FUNCTION public.products_search_tags_auto();


--
-- Name: suppliers suppliers_sync_contato_trg; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER suppliers_sync_contato_trg BEFORE INSERT OR UPDATE ON public.suppliers FOR EACH ROW EXECUTE FUNCTION public.suppliers_sync_contato();


--
-- Name: produtos trg_catalog_legacy_product_delete; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_catalog_legacy_product_delete BEFORE DELETE ON public.produtos FOR EACH ROW EXECUTE FUNCTION catalog.trg_legacy_product_delete();


--
-- Name: produtos trg_catalog_mirror_legacy_product; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_catalog_mirror_legacy_product AFTER INSERT OR UPDATE ON public.produtos FOR EACH ROW EXECUTE FUNCTION catalog.trg_mirror_legacy_product();


--
-- Name: brands trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.brands FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: device_model_aliases trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.device_model_aliases FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: device_models trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.device_models FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: manufacturers trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.manufacturers FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: order_catalog_category_brand_exclusions trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.order_catalog_category_brand_exclusions FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: order_catalog_category_brand_policies trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.order_catalog_category_brand_policies FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: order_catalog_category_visibility_overrides trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.order_catalog_category_visibility_overrides FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: order_reservation_settings trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.order_reservation_settings FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: panel_catalog_source_settings trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.panel_catalog_source_settings FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: product_categories trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.product_categories FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: product_category_links trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.product_category_links FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: product_device_models trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.product_device_models FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: product_identifiers trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.product_identifiers FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: product_management_profiles trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.product_management_profiles FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: product_relations trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.product_relations FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: product_sources trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.product_sources FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: product_suppliers trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.product_suppliers FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: products trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.products FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: quality_levels trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.quality_levels FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: suppliers trg_notify_catalog_changed; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_notify_catalog_changed AFTER INSERT OR DELETE OR UPDATE ON public.suppliers FOR EACH ROW EXECUTE FUNCTION public.atual_notify_catalog_changed();


--
-- Name: product_device_models trg_refresh_bot_compat_links; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_refresh_bot_compat_links AFTER INSERT OR DELETE OR UPDATE ON public.product_device_models FOR EACH ROW EXECUTE FUNCTION catalog.tg_refresh_bot_compat_resolvida();


--
-- Name: device_models trg_refresh_bot_compat_models; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_refresh_bot_compat_models AFTER DELETE OR UPDATE ON public.device_models FOR EACH ROW EXECUTE FUNCTION catalog.tg_refresh_bot_compat_by_model();


--
-- Name: products trg_refresh_bot_compat_products; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_refresh_bot_compat_products AFTER INSERT OR DELETE OR UPDATE ON public.products FOR EACH ROW EXECUTE FUNCTION catalog.tg_refresh_bot_compat_resolvida();


--
-- Name: product_device_models trg_refresh_product_manufacturer_code; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_refresh_product_manufacturer_code AFTER INSERT OR DELETE OR UPDATE ON public.product_device_models FOR EACH ROW EXECUTE FUNCTION catalog.tg_refresh_product_manufacturer_code();


--
-- Name: print_agent_queue wa4_capture; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER wa4_capture BEFORE INSERT OR UPDATE ON public.print_agent_queue FOR EACH ROW EXECUTE FUNCTION public.wa4_capture();


--
-- Name: customer_order_checkouts wa4_guard_payment; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER wa4_guard_payment BEFORE INSERT OR UPDATE ON public.customer_order_checkouts FOR EACH ROW EXECUTE FUNCTION public.wa4_guard_payment();


--
-- Name: print_agent_queue wa4_keep_key; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER wa4_keep_key BEFORE DELETE OR UPDATE ON public.print_agent_queue FOR EACH ROW EXECUTE FUNCTION public.wa4_keep_key();


--
-- Name: categories categories_default_warranty_policy_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.categories
    ADD CONSTRAINT categories_default_warranty_policy_id_fkey FOREIGN KEY (default_warranty_policy_id) REFERENCES catalog.warranty_policies(id);


--
-- Name: categories categories_parent_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.categories
    ADD CONSTRAINT categories_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES catalog.categories(id);


--
-- Name: device_models device_models_brand_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.device_models
    ADD CONSTRAINT device_models_brand_id_fkey FOREIGN KEY (brand_id) REFERENCES catalog.brands(id);


--
-- Name: inventory_balance inventory_balance_product_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.inventory_balance
    ADD CONSTRAINT inventory_balance_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id) ON DELETE CASCADE;


--
-- Name: inventory_lots inventory_lots_product_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.inventory_lots
    ADD CONSTRAINT inventory_lots_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id);


--
-- Name: inventory_units inventory_units_lot_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.inventory_units
    ADD CONSTRAINT inventory_units_lot_id_fkey FOREIGN KEY (lot_id) REFERENCES catalog.inventory_lots(id);


--
-- Name: inventory_units inventory_units_product_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.inventory_units
    ADD CONSTRAINT inventory_units_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id);


--
-- Name: model_compatibility_inventory model_compatibility_inventory_batch_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.model_compatibility_inventory
    ADD CONSTRAINT model_compatibility_inventory_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES device_registry.import_batches(batch_id);


--
-- Name: model_normalization_inventory model_normalization_inventory_batch_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.model_normalization_inventory
    ADD CONSTRAINT model_normalization_inventory_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES device_registry.import_batches(batch_id);


--
-- Name: model_normalization_inventory model_normalization_inventory_device_registry_model_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.model_normalization_inventory
    ADD CONSTRAINT model_normalization_inventory_device_registry_model_id_fkey FOREIGN KEY (device_registry_model_id) REFERENCES device_registry.models(model_id);


--
-- Name: model_normalization_inventory model_normalization_inventory_public_device_model_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.model_normalization_inventory
    ADD CONSTRAINT model_normalization_inventory_public_device_model_id_fkey FOREIGN KEY (public_device_model_id) REFERENCES public.device_models(id);


--
-- Name: model_normalization_runtime_audit model_normalization_runtime_audit_batch_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.model_normalization_runtime_audit
    ADD CONSTRAINT model_normalization_runtime_audit_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES device_registry.import_batches(batch_id);


--
-- Name: product_aliases product_aliases_product_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_aliases
    ADD CONSTRAINT product_aliases_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id) ON DELETE CASCADE;


--
-- Name: product_attributes product_attributes_product_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_attributes
    ADD CONSTRAINT product_attributes_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id) ON DELETE CASCADE;


--
-- Name: product_families product_families_brand_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_families
    ADD CONSTRAINT product_families_brand_id_fkey FOREIGN KEY (brand_id) REFERENCES catalog.brands(id);


--
-- Name: product_families product_families_category_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_families
    ADD CONSTRAINT product_families_category_id_fkey FOREIGN KEY (category_id) REFERENCES catalog.categories(id);


--
-- Name: product_field_overrides product_field_overrides_product_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_field_overrides
    ADD CONSTRAINT product_field_overrides_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id) ON DELETE CASCADE;


--
-- Name: product_identifiers product_identifiers_product_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_identifiers
    ADD CONSTRAINT product_identifiers_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id) ON DELETE CASCADE;


--
-- Name: product_images product_images_product_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_images
    ADD CONSTRAINT product_images_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id) ON DELETE CASCADE;


--
-- Name: product_sources product_sources_product_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.product_sources
    ADD CONSTRAINT product_sources_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id) ON DELETE CASCADE;


--
-- Name: products products_brand_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.products
    ADD CONSTRAINT products_brand_id_fkey FOREIGN KEY (brand_id) REFERENCES catalog.brands(id);


--
-- Name: products products_category_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.products
    ADD CONSTRAINT products_category_id_fkey FOREIGN KEY (category_id) REFERENCES catalog.categories(id);


--
-- Name: products products_device_model_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.products
    ADD CONSTRAINT products_device_model_id_fkey FOREIGN KEY (device_model_id) REFERENCES catalog.device_models(id);


--
-- Name: products products_family_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.products
    ADD CONSTRAINT products_family_id_fkey FOREIGN KEY (family_id) REFERENCES catalog.product_families(id);


--
-- Name: products products_warranty_policy_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.products
    ADD CONSTRAINT products_warranty_policy_id_fkey FOREIGN KEY (warranty_policy_id) REFERENCES catalog.warranty_policies(id);


--
-- Name: stock_movements stock_movements_product_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.stock_movements
    ADD CONSTRAINT stock_movements_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id);


--
-- Name: sync_conflicts sync_conflicts_product_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.sync_conflicts
    ADD CONSTRAINT sync_conflicts_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id);


--
-- Name: sync_outbox sync_outbox_product_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.sync_outbox
    ADD CONSTRAINT sync_outbox_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id);


--
-- Name: unit_events unit_events_unit_id_fkey; Type: FK CONSTRAINT; Schema: catalog; Owner: -
--

ALTER TABLE ONLY catalog.unit_events
    ADD CONSTRAINT unit_events_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES catalog.inventory_units(id) ON DELETE CASCADE;


--
-- Name: brands brands_batch_id_fkey; Type: FK CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.brands
    ADD CONSTRAINT brands_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES device_registry.import_batches(batch_id) ON DELETE CASCADE;


--
-- Name: legacy_map legacy_map_batch_id_fkey; Type: FK CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.legacy_map
    ADD CONSTRAINT legacy_map_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES device_registry.import_batches(batch_id) ON DELETE CASCADE;


--
-- Name: legacy_map legacy_map_brand_id_fkey; Type: FK CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.legacy_map
    ADD CONSTRAINT legacy_map_brand_id_fkey FOREIGN KEY (brand_id) REFERENCES device_registry.brands(brand_id);


--
-- Name: models models_batch_id_fkey; Type: FK CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.models
    ADD CONSTRAINT models_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES device_registry.import_batches(batch_id) ON DELETE CASCADE;


--
-- Name: models models_brand_id_fkey; Type: FK CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.models
    ADD CONSTRAINT models_brand_id_fkey FOREIGN KEY (brand_id) REFERENCES device_registry.brands(brand_id);


--
-- Name: technical_codes technical_codes_batch_id_fkey; Type: FK CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.technical_codes
    ADD CONSTRAINT technical_codes_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES device_registry.import_batches(batch_id) ON DELETE CASCADE;


--
-- Name: technical_codes technical_codes_model_id_fkey; Type: FK CONSTRAINT; Schema: device_registry; Owner: -
--

ALTER TABLE ONLY device_registry.technical_codes
    ADD CONSTRAINT technical_codes_model_id_fkey FOREIGN KEY (model_id) REFERENCES device_registry.models(model_id);


--
-- Name: ap_delivery ap_delivery_contact_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.ap_delivery
    ADD CONSTRAINT ap_delivery_contact_fkey FOREIGN KEY (contact) REFERENCES ops.ap_contacts(id);


--
-- Name: attendance_messages attendance_messages_attendance_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.attendance_messages
    ADD CONSTRAINT attendance_messages_attendance_id_fkey FOREIGN KEY (attendance_id) REFERENCES ops.attendances(id) ON DELETE CASCADE;


--
-- Name: attendances attendances_client_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.attendances
    ADD CONSTRAINT attendances_client_id_fkey FOREIGN KEY (client_id) REFERENCES ops.clients(id) ON DELETE SET NULL;


--
-- Name: bot_dictionary_terms bot_dictionary_terms_release_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.bot_dictionary_terms
    ADD CONSTRAINT bot_dictionary_terms_release_id_fkey FOREIGN KEY (release_id) REFERENCES ops.bot_dictionary_releases(id);


--
-- Name: chat_controls chat_controls_assigned_collaborator_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.chat_controls
    ADD CONSTRAINT chat_controls_assigned_collaborator_id_fkey FOREIGN KEY (assigned_collaborator_id) REFERENCES ops.internal_numbers(id) ON DELETE SET NULL;


--
-- Name: client_commercial_profiles client_commercial_profiles_client_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.client_commercial_profiles
    ADD CONSTRAINT client_commercial_profiles_client_id_fkey FOREIGN KEY (client_id) REFERENCES ops.clients(id) ON DELETE CASCADE;


--
-- Name: client_identities client_identities_client_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.client_identities
    ADD CONSTRAINT client_identities_client_id_fkey FOREIGN KEY (client_id) REFERENCES ops.clients(id) ON DELETE CASCADE;


--
-- Name: collaborator_devices collaborator_devices_collaborator_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_devices
    ADD CONSTRAINT collaborator_devices_collaborator_id_fkey FOREIGN KEY (collaborator_id) REFERENCES ops.internal_numbers(id) ON DELETE CASCADE;


--
-- Name: collaborator_functions collaborator_functions_collaborator_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_functions
    ADD CONSTRAINT collaborator_functions_collaborator_id_fkey FOREIGN KEY (collaborator_id) REFERENCES ops.internal_numbers(id) ON DELETE CASCADE;


--
-- Name: collaborator_functions collaborator_functions_function_key_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_functions
    ADD CONSTRAINT collaborator_functions_function_key_fkey FOREIGN KEY (function_key) REFERENCES ops.function_definitions(function_key) ON DELETE CASCADE;


--
-- Name: collaborator_logins collaborator_logins_collaborator_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_logins
    ADD CONSTRAINT collaborator_logins_collaborator_id_fkey FOREIGN KEY (collaborator_id) REFERENCES ops.internal_numbers(id) ON DELETE CASCADE;


--
-- Name: collaborator_permissions collaborator_permissions_collaborator_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_permissions
    ADD CONSTRAINT collaborator_permissions_collaborator_id_fkey FOREIGN KEY (collaborator_id) REFERENCES ops.internal_numbers(id) ON DELETE CASCADE;


--
-- Name: collaborator_permissions collaborator_permissions_permission_key_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_permissions
    ADD CONSTRAINT collaborator_permissions_permission_key_fkey FOREIGN KEY (permission_key) REFERENCES ops.permission_definitions(permission_key) ON DELETE CASCADE;


--
-- Name: collaborator_presence collaborator_presence_collaborator_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_presence
    ADD CONSTRAINT collaborator_presence_collaborator_id_fkey FOREIGN KEY (collaborator_id) REFERENCES ops.internal_numbers(id) ON DELETE CASCADE;


--
-- Name: collaborator_presence_events collaborator_presence_events_collaborator_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_presence_events
    ADD CONSTRAINT collaborator_presence_events_collaborator_id_fkey FOREIGN KEY (collaborator_id) REFERENCES ops.internal_numbers(id) ON DELETE CASCADE;


--
-- Name: collaborator_sessions collaborator_sessions_collaborator_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.collaborator_sessions
    ADD CONSTRAINT collaborator_sessions_collaborator_id_fkey FOREIGN KEY (collaborator_id) REFERENCES ops.internal_numbers(id) ON DELETE CASCADE;


--
-- Name: device_pair_tokens device_pair_tokens_collaborator_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.device_pair_tokens
    ADD CONSTRAINT device_pair_tokens_collaborator_id_fkey FOREIGN KEY (collaborator_id) REFERENCES ops.internal_numbers(id) ON DELETE CASCADE;


--
-- Name: function_permissions function_permissions_function_key_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.function_permissions
    ADD CONSTRAINT function_permissions_function_key_fkey FOREIGN KEY (function_key) REFERENCES ops.function_definitions(function_key) ON DELETE CASCADE;


--
-- Name: function_permissions function_permissions_permission_key_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.function_permissions
    ADD CONSTRAINT function_permissions_permission_key_fkey FOREIGN KEY (permission_key) REFERENCES ops.permission_definitions(permission_key) ON DELETE CASCADE;


--
-- Name: help_pending_events help_pending_events_pending_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.help_pending_events
    ADD CONSTRAINT help_pending_events_pending_id_fkey FOREIGN KEY (pending_id) REFERENCES ops.help_pendings(id) ON DELETE CASCADE;


--
-- Name: help_pendings help_pendings_attendance_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.help_pendings
    ADD CONSTRAINT help_pendings_attendance_id_fkey FOREIGN KEY (attendance_id) REFERENCES ops.attendances(id) ON DELETE CASCADE;


--
-- Name: help_pendings help_pendings_client_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.help_pendings
    ADD CONSTRAINT help_pendings_client_id_fkey FOREIGN KEY (client_id) REFERENCES ops.clients(id) ON DELETE SET NULL;


--
-- Name: human_bridge_dedup human_bridge_dedup_pending_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.human_bridge_dedup
    ADD CONSTRAINT human_bridge_dedup_pending_id_fkey FOREIGN KEY (pending_id) REFERENCES ops.help_pendings(id) ON DELETE CASCADE;


--
-- Name: workstation_sessions workstation_sessions_collaborator_id_fkey; Type: FK CONSTRAINT; Schema: ops; Owner: -
--

ALTER TABLE ONLY ops.workstation_sessions
    ADD CONSTRAINT workstation_sessions_collaborator_id_fkey FOREIGN KEY (collaborator_id) REFERENCES ops.internal_numbers(id) ON DELETE CASCADE;


--
-- Name: bot_order_message_events bot_order_message_events_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bot_order_message_events
    ADD CONSTRAINT bot_order_message_events_order_id_fkey FOREIGN KEY (order_id) REFERENCES public.customer_orders(id) ON DELETE RESTRICT;


--
-- Name: bot_product_aliases bot_product_aliases_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.bot_product_aliases
    ADD CONSTRAINT bot_product_aliases_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: cases cases_contact_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cases
    ADD CONSTRAINT cases_contact_id_fkey FOREIGN KEY (contact_id) REFERENCES public.contacts(id);


--
-- Name: contact_aliases contact_aliases_contact_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.contact_aliases
    ADD CONSTRAINT contact_aliases_contact_id_fkey FOREIGN KEY (contact_id) REFERENCES public.contacts(id) ON DELETE CASCADE;


--
-- Name: customer_credit_entries customer_credit_entries_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_credit_entries
    ADD CONSTRAINT customer_credit_entries_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.contacts(id);


--
-- Name: customer_credit_entries customer_credit_entries_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_credit_entries
    ADD CONSTRAINT customer_credit_entries_order_id_fkey FOREIGN KEY (order_id) REFERENCES public.customer_orders(id);


--
-- Name: customer_credit_entries customer_credit_entries_return_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_credit_entries
    ADD CONSTRAINT customer_credit_entries_return_id_fkey FOREIGN KEY (return_id) REFERENCES public.customer_returns(id);


--
-- Name: customer_order_checkouts customer_order_checkouts_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_checkouts
    ADD CONSTRAINT customer_order_checkouts_order_id_fkey FOREIGN KEY (order_id) REFERENCES public.customer_orders(id) ON DELETE RESTRICT;


--
-- Name: customer_order_events customer_order_events_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_events
    ADD CONSTRAINT customer_order_events_order_id_fkey FOREIGN KEY (order_id) REFERENCES public.customer_orders(id) ON DELETE CASCADE;


--
-- Name: customer_order_items customer_order_items_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_items
    ADD CONSTRAINT customer_order_items_order_id_fkey FOREIGN KEY (order_id) REFERENCES public.customer_orders(id) ON DELETE CASCADE;


--
-- Name: customer_order_items customer_order_items_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_items
    ADD CONSTRAINT customer_order_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE RESTRICT;


--
-- Name: customer_order_items customer_order_items_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_items
    ADD CONSTRAINT customer_order_items_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE SET NULL;


--
-- Name: customer_order_number_reservations customer_order_number_reservations_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_number_reservations
    ADD CONSTRAINT customer_order_number_reservations_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.contacts(id) ON DELETE RESTRICT;


--
-- Name: customer_order_sellers customer_order_sellers_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_sellers
    ADD CONSTRAINT customer_order_sellers_order_id_fkey FOREIGN KEY (order_id) REFERENCES public.customer_orders(id) ON DELETE RESTRICT;


--
-- Name: customer_order_sellers customer_order_sellers_seller_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_sellers
    ADD CONSTRAINT customer_order_sellers_seller_id_fkey FOREIGN KEY (seller_id) REFERENCES public.sales_staff(id) ON DELETE RESTRICT;


--
-- Name: customer_order_stock_reservations customer_order_stock_reservations_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_stock_reservations
    ADD CONSTRAINT customer_order_stock_reservations_order_id_fkey FOREIGN KEY (order_id) REFERENCES public.customer_orders(id) ON DELETE RESTRICT;


--
-- Name: customer_order_stock_reservations customer_order_stock_reservations_order_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_stock_reservations
    ADD CONSTRAINT customer_order_stock_reservations_order_item_id_fkey FOREIGN KEY (order_item_id) REFERENCES public.customer_order_items(id) ON DELETE RESTRICT;


--
-- Name: customer_order_stock_reservations customer_order_stock_reservations_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_stock_reservations
    ADD CONSTRAINT customer_order_stock_reservations_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE RESTRICT;


--
-- Name: customer_orders customer_orders_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_orders
    ADD CONSTRAINT customer_orders_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.contacts(id) ON DELETE RESTRICT;


--
-- Name: customer_return_events customer_return_events_return_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_return_events
    ADD CONSTRAINT customer_return_events_return_id_fkey FOREIGN KEY (return_id) REFERENCES public.customer_returns(id) ON DELETE CASCADE;


--
-- Name: customer_return_refund_vouchers customer_return_refund_vouchers_return_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_return_refund_vouchers
    ADD CONSTRAINT customer_return_refund_vouchers_return_id_fkey FOREIGN KEY (return_id) REFERENCES public.customer_returns(id) ON DELETE RESTRICT;


--
-- Name: customer_return_sellers customer_return_sellers_return_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_return_sellers
    ADD CONSTRAINT customer_return_sellers_return_id_fkey FOREIGN KEY (return_id) REFERENCES public.customer_returns(id) ON DELETE RESTRICT;


--
-- Name: customer_return_sellers customer_return_sellers_seller_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_return_sellers
    ADD CONSTRAINT customer_return_sellers_seller_id_fkey FOREIGN KEY (seller_id) REFERENCES public.sales_staff(id) ON DELETE RESTRICT;


--
-- Name: customer_returns customer_returns_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_returns
    ADD CONSTRAINT customer_returns_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.contacts(id) ON DELETE RESTRICT;


--
-- Name: customer_returns customer_returns_exchange_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_returns
    ADD CONSTRAINT customer_returns_exchange_supplier_id_fkey FOREIGN KEY (exchange_supplier_id) REFERENCES public.suppliers(id) ON DELETE SET NULL;


--
-- Name: customer_returns customer_returns_film_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_returns
    ADD CONSTRAINT customer_returns_film_product_id_fkey FOREIGN KEY (film_product_id) REFERENCES public.products(id) ON DELETE SET NULL;


--
-- Name: customer_returns customer_returns_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_returns
    ADD CONSTRAINT customer_returns_order_id_fkey FOREIGN KEY (order_id) REFERENCES public.customer_orders(id) ON DELETE RESTRICT;


--
-- Name: customer_returns customer_returns_order_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_returns
    ADD CONSTRAINT customer_returns_order_item_id_fkey FOREIGN KEY (order_item_id) REFERENCES public.customer_order_items(id) ON DELETE RESTRICT;


--
-- Name: customer_returns customer_returns_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_returns
    ADD CONSTRAINT customer_returns_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE SET NULL;


--
-- Name: customer_returns customer_returns_replacement_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_returns
    ADD CONSTRAINT customer_returns_replacement_product_id_fkey FOREIGN KEY (replacement_product_id) REFERENCES public.products(id) ON DELETE SET NULL;


--
-- Name: customer_returns customer_returns_warranty_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_returns
    ADD CONSTRAINT customer_returns_warranty_id_fkey FOREIGN KEY (warranty_id) REFERENCES public.warranties(id) ON DELETE SET NULL;


--
-- Name: device_model_aliases device_model_aliases_device_model_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.device_model_aliases
    ADD CONSTRAINT device_model_aliases_device_model_id_fkey FOREIGN KEY (device_model_id) REFERENCES public.device_models(id) ON DELETE CASCADE;


--
-- Name: device_models device_models_brand_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.device_models
    ADD CONSTRAINT device_models_brand_id_fkey FOREIGN KEY (brand_id) REFERENCES public.brands(id);


--
-- Name: interactions interactions_case_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.interactions
    ADD CONSTRAINT interactions_case_id_fkey FOREIGN KEY (case_id) REFERENCES public.cases(id);


--
-- Name: interactions interactions_contact_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.interactions
    ADD CONSTRAINT interactions_contact_id_fkey FOREIGN KEY (contact_id) REFERENCES public.contacts(id);


--
-- Name: minimum_stock_rule_assignments minimum_stock_rule_assignments_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_rule_assignments
    ADD CONSTRAINT minimum_stock_rule_assignments_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: minimum_stock_rule_assignments minimum_stock_rule_assignments_rule_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_rule_assignments
    ADD CONSTRAINT minimum_stock_rule_assignments_rule_id_fkey FOREIGN KEY (rule_id) REFERENCES public.minimum_stock_rules(id);


--
-- Name: minimum_stock_rules minimum_stock_rules_category_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_rules
    ADD CONSTRAINT minimum_stock_rules_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.product_categories(id);


--
-- Name: minimum_stock_rules minimum_stock_rules_device_brand_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_rules
    ADD CONSTRAINT minimum_stock_rules_device_brand_id_fkey FOREIGN KEY (device_brand_id) REFERENCES public.brands(id);


--
-- Name: minimum_stock_rules minimum_stock_rules_part_manufacturer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_rules
    ADD CONSTRAINT minimum_stock_rules_part_manufacturer_id_fkey FOREIGN KEY (part_manufacturer_id) REFERENCES public.manufacturers(id);


--
-- Name: minimum_stock_rules minimum_stock_rules_quality_level_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_rules
    ADD CONSTRAINT minimum_stock_rules_quality_level_id_fkey FOREIGN KEY (quality_level_id) REFERENCES public.quality_levels(id);


--
-- Name: minimum_stock_rules minimum_stock_rules_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_rules
    ADD CONSTRAINT minimum_stock_rules_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id);


--
-- Name: order_catalog_category_brand_exclusions order_catalog_category_brand_exclusions_brand_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.order_catalog_category_brand_exclusions
    ADD CONSTRAINT order_catalog_category_brand_exclusions_brand_id_fkey FOREIGN KEY (brand_id) REFERENCES public.brands(id);


--
-- Name: order_catalog_category_brand_exclusions order_catalog_category_brand_exclusions_category_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.order_catalog_category_brand_exclusions
    ADD CONSTRAINT order_catalog_category_brand_exclusions_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.product_categories(id);


--
-- Name: order_catalog_category_brand_policies order_catalog_category_brand_policies_category_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.order_catalog_category_brand_policies
    ADD CONSTRAINT order_catalog_category_brand_policies_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.product_categories(id) ON DELETE CASCADE;


--
-- Name: order_catalog_category_visibility_overrides order_catalog_category_visibility_overrides_category_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.order_catalog_category_visibility_overrides
    ADD CONSTRAINT order_catalog_category_visibility_overrides_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.product_categories(id);


--
-- Name: panel_access_permissions panel_access_permissions_access_level_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_access_permissions
    ADD CONSTRAINT panel_access_permissions_access_level_id_fkey FOREIGN KEY (access_level_id) REFERENCES public.panel_access_levels(id) ON DELETE CASCADE;


--
-- Name: panel_collaborator_profiles panel_collaborator_profiles_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_collaborator_profiles
    ADD CONSTRAINT panel_collaborator_profiles_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.panel_users(id) ON DELETE CASCADE;


--
-- Name: panel_finance_users panel_finance_users_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_finance_users
    ADD CONSTRAINT panel_finance_users_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.panel_users(id) ON DELETE CASCADE;


--
-- Name: panel_owner_equivalences panel_owner_equivalences_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_owner_equivalences
    ADD CONSTRAINT panel_owner_equivalences_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.panel_users(id) ON DELETE RESTRICT;


--
-- Name: panel_sessions panel_sessions_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_sessions
    ADD CONSTRAINT panel_sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.panel_users(id) ON DELETE CASCADE;


--
-- Name: panel_user_permissions panel_user_permissions_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_user_permissions
    ADD CONSTRAINT panel_user_permissions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.panel_users(id) ON DELETE CASCADE;


--
-- Name: panel_user_temporary_permissions panel_user_temporary_permissions_granted_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_user_temporary_permissions
    ADD CONSTRAINT panel_user_temporary_permissions_granted_by_fkey FOREIGN KEY (granted_by) REFERENCES public.panel_users(id) ON DELETE SET NULL;


--
-- Name: panel_user_temporary_permissions panel_user_temporary_permissions_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_user_temporary_permissions
    ADD CONSTRAINT panel_user_temporary_permissions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.panel_users(id) ON DELETE CASCADE;


--
-- Name: panel_users panel_users_access_level_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.panel_users
    ADD CONSTRAINT panel_users_access_level_id_fkey FOREIGN KEY (access_level_id) REFERENCES public.panel_access_levels(id) ON DELETE RESTRICT;


--
-- Name: physical_inventory_scans physical_inventory_scans_identifier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.physical_inventory_scans
    ADD CONSTRAINT physical_inventory_scans_identifier_id_fkey FOREIGN KEY (identifier_id) REFERENCES public.product_identifiers(id) ON DELETE SET NULL;


--
-- Name: physical_inventory_scans physical_inventory_scans_scanned_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.physical_inventory_scans
    ADD CONSTRAINT physical_inventory_scans_scanned_by_user_id_fkey FOREIGN KEY (scanned_by_user_id) REFERENCES public.panel_users(id) ON DELETE SET NULL;


--
-- Name: physical_inventory_scans physical_inventory_scans_session_id_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.physical_inventory_scans
    ADD CONSTRAINT physical_inventory_scans_session_id_product_id_fkey FOREIGN KEY (session_id, product_id) REFERENCES public.physical_inventory_session_items(session_id, product_id) ON DELETE CASCADE;


--
-- Name: physical_inventory_session_items physical_inventory_session_items_counted_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.physical_inventory_session_items
    ADD CONSTRAINT physical_inventory_session_items_counted_by_user_id_fkey FOREIGN KEY (counted_by_user_id) REFERENCES public.panel_users(id) ON DELETE SET NULL;


--
-- Name: physical_inventory_session_items physical_inventory_session_items_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.physical_inventory_session_items
    ADD CONSTRAINT physical_inventory_session_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE RESTRICT;


--
-- Name: physical_inventory_session_items physical_inventory_session_items_session_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.physical_inventory_session_items
    ADD CONSTRAINT physical_inventory_session_items_session_id_fkey FOREIGN KEY (session_id) REFERENCES public.physical_inventory_sessions(id) ON DELETE CASCADE;


--
-- Name: print_agent_queue_events print_agent_queue_events_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_queue_events
    ADD CONSTRAINT print_agent_queue_events_order_id_fkey FOREIGN KEY (order_id) REFERENCES public.customer_orders(id) ON DELETE SET NULL;


--
-- Name: print_agent_queue_events print_agent_queue_events_queue_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_queue_events
    ADD CONSTRAINT print_agent_queue_events_queue_id_fkey FOREIGN KEY (queue_id) REFERENCES public.print_agent_queue(id) ON DELETE CASCADE;


--
-- Name: print_agent_queue print_agent_queue_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.print_agent_queue
    ADD CONSTRAINT print_agent_queue_order_id_fkey FOREIGN KEY (order_id) REFERENCES public.customer_orders(id);


--
-- Name: product_attributes product_attributes_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_attributes
    ADD CONSTRAINT product_attributes_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: product_categories product_categories_parent_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_categories
    ADD CONSTRAINT product_categories_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES public.product_categories(id);


--
-- Name: product_category_links product_category_links_category_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_category_links
    ADD CONSTRAINT product_category_links_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.product_categories(id);


--
-- Name: product_category_links product_category_links_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_category_links
    ADD CONSTRAINT product_category_links_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: product_device_models product_device_models_device_model_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_device_models
    ADD CONSTRAINT product_device_models_device_model_id_fkey FOREIGN KEY (device_model_id) REFERENCES public.device_models(id);


--
-- Name: product_device_models product_device_models_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_device_models
    ADD CONSTRAINT product_device_models_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: product_identifiers product_identifiers_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_identifiers
    ADD CONSTRAINT product_identifiers_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: product_management_profiles product_management_profiles_brand_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_management_profiles
    ADD CONSTRAINT product_management_profiles_brand_id_fkey FOREIGN KEY (brand_id) REFERENCES public.brands(id) ON DELETE SET NULL;


--
-- Name: product_management_profiles product_management_profiles_category_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_management_profiles
    ADD CONSTRAINT product_management_profiles_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.product_categories(id) ON DELETE SET NULL;


--
-- Name: product_management_profiles product_management_profiles_manufacturer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_management_profiles
    ADD CONSTRAINT product_management_profiles_manufacturer_id_fkey FOREIGN KEY (manufacturer_id) REFERENCES public.manufacturers(id) ON DELETE SET NULL;


--
-- Name: product_management_profiles product_management_profiles_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_management_profiles
    ADD CONSTRAINT product_management_profiles_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: product_management_profiles product_management_profiles_quality_level_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_management_profiles
    ADD CONSTRAINT product_management_profiles_quality_level_id_fkey FOREIGN KEY (quality_level_id) REFERENCES public.quality_levels(id) ON DELETE SET NULL;


--
-- Name: product_photos product_photos_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_photos
    ADD CONSTRAINT product_photos_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: product_relations product_relations_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_relations
    ADD CONSTRAINT product_relations_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: product_relations product_relations_related_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_relations
    ADD CONSTRAINT product_relations_related_product_id_fkey FOREIGN KEY (related_product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: product_sources product_sources_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_sources
    ADD CONSTRAINT product_sources_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id);


--
-- Name: product_suppliers product_suppliers_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_suppliers
    ADD CONSTRAINT product_suppliers_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: product_suppliers product_suppliers_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_suppliers
    ADD CONSTRAINT product_suppliers_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE RESTRICT;


--
-- Name: products products_brand_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_brand_id_fkey FOREIGN KEY (brand_id) REFERENCES public.brands(id);


--
-- Name: products products_category_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.product_categories(id);


--
-- Name: products products_manufacturer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_manufacturer_id_fkey FOREIGN KEY (manufacturer_id) REFERENCES public.manufacturers(id);


--
-- Name: products products_quality_level_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_quality_level_id_fkey FOREIGN KEY (quality_level_id) REFERENCES public.quality_levels(id);


--
-- Name: promotional_sent_log promotional_sent_log_program_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.promotional_sent_log
    ADD CONSTRAINT promotional_sent_log_program_id_fkey FOREIGN KEY (program_id) REFERENCES public.promotional_programs(id);


--
-- Name: quality_suppliers quality_suppliers_quality_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quality_suppliers
    ADD CONSTRAINT quality_suppliers_quality_id_fkey FOREIGN KEY (quality_id) REFERENCES public.quality_levels(id) ON DELETE CASCADE;


--
-- Name: quality_suppliers quality_suppliers_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quality_suppliers
    ADD CONSTRAINT quality_suppliers_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE CASCADE;


--
-- Name: replenishment_document_items replenishment_document_items_document_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_document_items
    ADD CONSTRAINT replenishment_document_items_document_id_fkey FOREIGN KEY (document_id) REFERENCES public.replenishment_documents(id) ON DELETE RESTRICT;


--
-- Name: replenishment_document_items replenishment_document_items_exchange_queue_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_document_items
    ADD CONSTRAINT replenishment_document_items_exchange_queue_id_fkey FOREIGN KEY (exchange_queue_id) REFERENCES public.supplier_exchange_queue(id) ON DELETE RESTRICT;


--
-- Name: replenishment_document_items replenishment_document_items_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_document_items
    ADD CONSTRAINT replenishment_document_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE RESTRICT;


--
-- Name: replenishment_purchase_offsets replenishment_purchase_offsets_exchange_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_purchase_offsets
    ADD CONSTRAINT replenishment_purchase_offsets_exchange_item_id_fkey FOREIGN KEY (exchange_item_id) REFERENCES public.replenishment_document_items(id) ON DELETE RESTRICT;


--
-- Name: replenishment_purchase_offsets replenishment_purchase_offsets_purchase_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_purchase_offsets
    ADD CONSTRAINT replenishment_purchase_offsets_purchase_item_id_fkey FOREIGN KEY (purchase_item_id) REFERENCES public.replenishment_document_items(id) ON DELETE RESTRICT;


--
-- Name: replenishment_receipt_items replenishment_receipt_items_document_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.replenishment_receipt_items
    ADD CONSTRAINT replenishment_receipt_items_document_item_id_fkey FOREIGN KEY (document_item_id) REFERENCES public.replenishment_document_items(id) ON DELETE RESTRICT;


--
-- Name: sales_quotes sales_quotes_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_quotes
    ADD CONSTRAINT sales_quotes_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.contacts(id) ON DELETE RESTRICT;


--
-- Name: sales_quotes sales_quotes_seller_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_quotes
    ADD CONSTRAINT sales_quotes_seller_id_fkey FOREIGN KEY (seller_id) REFERENCES public.sales_staff(id) ON DELETE RESTRICT;


--
-- Name: sales_staff sales_staff_collaborator_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_staff
    ADD CONSTRAINT sales_staff_collaborator_id_fkey FOREIGN KEY (collaborator_id) REFERENCES public.panel_users(id) ON DELETE SET NULL;


--
-- Name: shopping_manual_items shopping_manual_items_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shopping_manual_items
    ADD CONSTRAINT shopping_manual_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id);


--
-- Name: shopping_manual_items shopping_manual_items_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shopping_manual_items
    ADD CONSTRAINT shopping_manual_items_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id);


--
-- Name: shopping_quantity_overrides shopping_quantity_overrides_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shopping_quantity_overrides
    ADD CONSTRAINT shopping_quantity_overrides_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id);


--
-- Name: supplier_exchange_queue supplier_exchange_queue_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_exchange_queue
    ADD CONSTRAINT supplier_exchange_queue_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.contacts(id) ON DELETE RESTRICT;


--
-- Name: supplier_exchange_queue supplier_exchange_queue_order_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_exchange_queue
    ADD CONSTRAINT supplier_exchange_queue_order_item_id_fkey FOREIGN KEY (order_item_id) REFERENCES public.customer_order_items(id) ON DELETE RESTRICT;


--
-- Name: supplier_exchange_queue supplier_exchange_queue_return_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_exchange_queue
    ADD CONSTRAINT supplier_exchange_queue_return_id_fkey FOREIGN KEY (return_id) REFERENCES public.customer_returns(id) ON DELETE RESTRICT;


--
-- Name: supplier_exchange_queue supplier_exchange_queue_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_exchange_queue
    ADD CONSTRAINT supplier_exchange_queue_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE SET NULL;


--
-- Name: supplier_screen_refund_items supplier_screen_refund_items_list_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_screen_refund_items
    ADD CONSTRAINT supplier_screen_refund_items_list_id_fkey FOREIGN KEY (list_id) REFERENCES public.supplier_screen_refund_lists(id) ON DELETE RESTRICT;


--
-- Name: supplier_screen_refund_items supplier_screen_refund_items_queue_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_screen_refund_items
    ADD CONSTRAINT supplier_screen_refund_items_queue_id_fkey FOREIGN KEY (queue_id) REFERENCES public.supplier_exchange_queue(id) ON DELETE RESTRICT;


--
-- Name: supplier_screen_refund_lists supplier_screen_refund_lists_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_screen_refund_lists
    ADD CONSTRAINT supplier_screen_refund_lists_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE RESTRICT;


--
-- Name: supplier_screen_refund_payments supplier_screen_refund_payments_list_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_screen_refund_payments
    ADD CONSTRAINT supplier_screen_refund_payments_list_id_fkey FOREIGN KEY (list_id) REFERENCES public.supplier_screen_refund_lists(id) ON DELETE RESTRICT;


--
-- Name: wa4_assistant_messages wa4_assistant_messages_session_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_assistant_messages
    ADD CONSTRAINT wa4_assistant_messages_session_id_fkey FOREIGN KEY (session_id) REFERENCES public.wa4_assistant_sessions(id) ON DELETE SET NULL;


--
-- Name: wa4_assistant_outbox wa4_assistant_outbox_session_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_assistant_outbox
    ADD CONSTRAINT wa4_assistant_outbox_session_id_fkey FOREIGN KEY (session_id) REFERENCES public.wa4_assistant_sessions(id) ON DELETE SET NULL;


--
-- Name: wa4_assistant_sessions wa4_assistant_sessions_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_assistant_sessions
    ADD CONSTRAINT wa4_assistant_sessions_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.contacts(id) ON DELETE SET NULL;


--
-- Name: wa4_assistant_sessions wa4_assistant_sessions_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_assistant_sessions
    ADD CONSTRAINT wa4_assistant_sessions_order_id_fkey FOREIGN KEY (order_id) REFERENCES public.customer_orders(id) ON DELETE SET NULL;


--
-- Name: wa4_assistant_sessions wa4_assistant_sessions_queue_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.wa4_assistant_sessions
    ADD CONSTRAINT wa4_assistant_sessions_queue_id_fkey FOREIGN KEY (queue_id) REFERENCES public.print_agent_queue(id) ON DELETE SET NULL;


--
-- Name: customer_order_checkouts wa4_same_order; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_order_checkouts
    ADD CONSTRAINT wa4_same_order FOREIGN KEY (wa4_queue_id, order_id) REFERENCES public.print_agent_queue(id, order_id) ON UPDATE RESTRICT ON DELETE RESTRICT;


--
-- Name: warranties warranties_order_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranties
    ADD CONSTRAINT warranties_order_item_id_fkey FOREIGN KEY (order_item_id) REFERENCES public.customer_order_items(id) ON DELETE RESTRICT;


--
-- Name: warranty_claim_events warranty_claim_events_claim_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranty_claim_events
    ADD CONSTRAINT warranty_claim_events_claim_id_fkey FOREIGN KEY (claim_id) REFERENCES public.warranty_claims(id) ON DELETE CASCADE;


--
-- Name: warranty_claims warranty_claims_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranty_claims
    ADD CONSTRAINT warranty_claims_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.contacts(id) ON DELETE RESTRICT;


--
-- Name: warranty_claims warranty_claims_order_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranty_claims
    ADD CONSTRAINT warranty_claims_order_item_id_fkey FOREIGN KEY (order_item_id) REFERENCES public.customer_order_items(id) ON DELETE RESTRICT;


--
-- Name: warranty_claims warranty_claims_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranty_claims
    ADD CONSTRAINT warranty_claims_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE SET NULL;


--
-- Name: warranty_claims warranty_claims_warranty_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranty_claims
    ADD CONSTRAINT warranty_claims_warranty_id_fkey FOREIGN KEY (warranty_id) REFERENCES public.warranties(id) ON DELETE RESTRICT;


--
-- Name: warranty_events warranty_events_warranty_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warranty_events
    ADD CONSTRAINT warranty_events_warranty_id_fkey FOREIGN KEY (warranty_id) REFERENCES public.warranties(id) ON DELETE CASCADE;


--
-- Name: purchase_list_items purchase_list_items_list_id_fkey; Type: FK CONSTRAINT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_list_items
    ADD CONSTRAINT purchase_list_items_list_id_fkey FOREIGN KEY (list_id) REFERENCES purchasing.purchase_lists(id) ON DELETE CASCADE;


--
-- Name: purchase_list_items purchase_list_items_product_id_fkey; Type: FK CONSTRAINT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_list_items
    ADD CONSTRAINT purchase_list_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id);


--
-- Name: purchase_order_items purchase_order_items_product_id_fkey; Type: FK CONSTRAINT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_order_items
    ADD CONSTRAINT purchase_order_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id);


--
-- Name: purchase_order_items purchase_order_items_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_order_items
    ADD CONSTRAINT purchase_order_items_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES purchasing.purchase_orders(id) ON DELETE CASCADE;


--
-- Name: purchase_orders purchase_orders_supplier_id_fkey; Type: FK CONSTRAINT; Schema: purchasing; Owner: -
--

ALTER TABLE ONLY purchasing.purchase_orders
    ADD CONSTRAINT purchase_orders_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES purchasing.suppliers(id);


--
-- Name: cash_movements cash_movements_actor_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.cash_movements
    ADD CONSTRAINT cash_movements_actor_fkey FOREIGN KEY (actor) REFERENCES ops.internal_numbers(id);


--
-- Name: cash_movements cash_movements_cash_session_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.cash_movements
    ADD CONSTRAINT cash_movements_cash_session_id_fkey FOREIGN KEY (cash_session_id) REFERENCES sales.cash_sessions(id) ON DELETE CASCADE;


--
-- Name: cash_sessions cash_sessions_closed_by_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.cash_sessions
    ADD CONSTRAINT cash_sessions_closed_by_fkey FOREIGN KEY (closed_by) REFERENCES ops.internal_numbers(id);


--
-- Name: cash_sessions cash_sessions_opened_by_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.cash_sessions
    ADD CONSTRAINT cash_sessions_opened_by_fkey FOREIGN KEY (opened_by) REFERENCES ops.internal_numbers(id);


--
-- Name: order_events order_events_order_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_events
    ADD CONSTRAINT order_events_order_id_fkey FOREIGN KEY (order_id) REFERENCES sales.orders(id) ON DELETE CASCADE;


--
-- Name: order_item_modifiers order_item_modifiers_order_item_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_item_modifiers
    ADD CONSTRAINT order_item_modifiers_order_item_id_fkey FOREIGN KEY (order_item_id) REFERENCES sales.order_items(id) ON DELETE CASCADE;


--
-- Name: order_items order_items_order_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_items
    ADD CONSTRAINT order_items_order_id_fkey FOREIGN KEY (order_id) REFERENCES sales.orders(id) ON DELETE CASCADE;


--
-- Name: order_items order_items_product_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_items
    ADD CONSTRAINT order_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id);


--
-- Name: order_operation_details order_operation_details_delivery_method_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_operation_details
    ADD CONSTRAINT order_operation_details_delivery_method_id_fkey FOREIGN KEY (delivery_method_id) REFERENCES sales.delivery_methods(id);


--
-- Name: order_operation_details order_operation_details_order_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.order_operation_details
    ADD CONSTRAINT order_operation_details_order_id_fkey FOREIGN KEY (order_id) REFERENCES sales.orders(id) ON DELETE CASCADE;


--
-- Name: orders orders_client_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.orders
    ADD CONSTRAINT orders_client_id_fkey FOREIGN KEY (client_id) REFERENCES ops.clients(id);


--
-- Name: orders orders_responsible_collaborator_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.orders
    ADD CONSTRAINT orders_responsible_collaborator_id_fkey FOREIGN KEY (responsible_collaborator_id) REFERENCES ops.internal_numbers(id);


--
-- Name: payment_cash_details payment_cash_details_payment_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.payment_cash_details
    ADD CONSTRAINT payment_cash_details_payment_id_fkey FOREIGN KEY (payment_id) REFERENCES sales.payments(id) ON DELETE CASCADE;


--
-- Name: payments payments_received_by_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.payments
    ADD CONSTRAINT payments_received_by_fkey FOREIGN KEY (received_by) REFERENCES ops.internal_numbers(id);


--
-- Name: payments payments_sale_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.payments
    ADD CONSTRAINT payments_sale_id_fkey FOREIGN KEY (sale_id) REFERENCES sales.sales(id) ON DELETE CASCADE;


--
-- Name: return_items return_items_return_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.return_items
    ADD CONSTRAINT return_items_return_id_fkey FOREIGN KEY (return_id) REFERENCES sales.returns(id) ON DELETE CASCADE;


--
-- Name: return_items return_items_sale_item_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.return_items
    ADD CONSTRAINT return_items_sale_item_id_fkey FOREIGN KEY (sale_item_id) REFERENCES sales.sale_items(id);


--
-- Name: return_items return_items_unit_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.return_items
    ADD CONSTRAINT return_items_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES catalog.inventory_units(id);


--
-- Name: returns returns_client_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.returns
    ADD CONSTRAINT returns_client_id_fkey FOREIGN KEY (client_id) REFERENCES ops.clients(id);


--
-- Name: returns returns_opened_by_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.returns
    ADD CONSTRAINT returns_opened_by_fkey FOREIGN KEY (opened_by) REFERENCES ops.internal_numbers(id);


--
-- Name: returns returns_sale_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.returns
    ADD CONSTRAINT returns_sale_id_fkey FOREIGN KEY (sale_id) REFERENCES sales.sales(id);


--
-- Name: sale_item_units sale_item_units_sale_item_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sale_item_units
    ADD CONSTRAINT sale_item_units_sale_item_id_fkey FOREIGN KEY (sale_item_id) REFERENCES sales.sale_items(id) ON DELETE CASCADE;


--
-- Name: sale_item_units sale_item_units_unit_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sale_item_units
    ADD CONSTRAINT sale_item_units_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES catalog.inventory_units(id);


--
-- Name: sale_items sale_items_product_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sale_items
    ADD CONSTRAINT sale_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES catalog.products(id);


--
-- Name: sale_items sale_items_sale_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sale_items
    ADD CONSTRAINT sale_items_sale_id_fkey FOREIGN KEY (sale_id) REFERENCES sales.sales(id) ON DELETE CASCADE;


--
-- Name: sales sales_client_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sales
    ADD CONSTRAINT sales_client_id_fkey FOREIGN KEY (client_id) REFERENCES ops.clients(id);


--
-- Name: sales sales_order_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sales
    ADD CONSTRAINT sales_order_id_fkey FOREIGN KEY (order_id) REFERENCES sales.orders(id);


--
-- Name: sales sales_sold_by_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.sales
    ADD CONSTRAINT sales_sold_by_fkey FOREIGN KEY (sold_by) REFERENCES ops.internal_numbers(id);


--
-- Name: warranty_claims warranty_claims_client_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.warranty_claims
    ADD CONSTRAINT warranty_claims_client_id_fkey FOREIGN KEY (client_id) REFERENCES ops.clients(id);


--
-- Name: warranty_claims warranty_claims_opened_by_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.warranty_claims
    ADD CONSTRAINT warranty_claims_opened_by_fkey FOREIGN KEY (opened_by) REFERENCES ops.internal_numbers(id);


--
-- Name: warranty_claims warranty_claims_replacement_unit_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.warranty_claims
    ADD CONSTRAINT warranty_claims_replacement_unit_id_fkey FOREIGN KEY (replacement_unit_id) REFERENCES catalog.inventory_units(id);


--
-- Name: warranty_claims warranty_claims_sale_item_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.warranty_claims
    ADD CONSTRAINT warranty_claims_sale_item_id_fkey FOREIGN KEY (sale_item_id) REFERENCES sales.sale_items(id);


--
-- Name: warranty_claims warranty_claims_unit_id_fkey; Type: FK CONSTRAINT; Schema: sales; Owner: -
--

ALTER TABLE ONLY sales.warranty_claims
    ADD CONSTRAINT warranty_claims_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES catalog.inventory_units(id);


--
-- PostgreSQL database dump complete
--


