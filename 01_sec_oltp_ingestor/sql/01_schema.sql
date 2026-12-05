-- World 1 operational OLTP schema for SEC EDGAR filings on Neon PostgreSQL.
-- Stores raw, schema-enforced SEC XBRL filings inside the dedicated `sec_raw` schema.
-- Requires logical replication enabled in Neon project settings for World 2 Debezium CDC.

create schema if not exists sec_raw;

create table if not exists sec_raw.companies (
    cik varchar(10) primary key
    , ticker varchar(16) not null
    , entity_name text not null
    , sic_code varchar(10)
    , sic_description text
    , industry_group varchar(64) not null default 'other'
    , sub_industry varchar(64)
    , fiscal_year_end varchar(4)
    , updated_at timestamptz not null default now()
);

create table if not exists sec_raw.filings (
    accession_number varchar(25) primary key
    , cik varchar(10) not null references sec_raw.companies (cik)
    , form_type varchar(16) not null check (form_type in ('10-K', '10-Q', '10-K/A', '10-Q/A'))
    , filing_date date not null
    , report_date date
    , fiscal_year integer not null
    , fiscal_period varchar(8) not null check (fiscal_period in ('FY', 'Q1', 'Q2', 'Q3', 'Q4'))
    , status varchar(24) not null default 'filed' check (status in ('filed', 'amended', 'restated'))
    , updated_at timestamptz not null default now()
);

create table if not exists sec_raw.xbrl_facts (
    fact_key text primary key
    , cik varchar(10) not null references sec_raw.companies (cik)
    , accession_number varchar(25) not null references sec_raw.filings (accession_number)
    , taxonomy varchar(32) not null
    , tag text not null
    , statement_type varchar(32) not null check (
        statement_type in ('income_statement', 'balance_sheet', 'cash_flow')
    )
    , period_type varchar(16) not null check (period_type in ('instant', 'duration'))
    , tag_scope varchar(32) not null default 'core'
    , unit varchar(32) not null
    , period_start date
    , period_end date not null
    , fiscal_year integer not null
    , fiscal_period varchar(8) not null check (fiscal_period in ('FY', 'Q1', 'Q2', 'Q3', 'Q4'))
    , val numeric(24, 4) not null
    , filed_date date not null
    , updated_at timestamptz not null default now()
    , constraint chk_xbrl_facts_period_type_start check (
        (period_type = 'instant' and period_start is null)
        or (period_type = 'duration' and period_start is not null)
    )
);

create index if not exists idx_companies_industry_ticker
    on sec_raw.companies (industry_group, ticker);

create index if not exists idx_filings_cik_period
    on sec_raw.filings (cik, fiscal_year, fiscal_period);

create index if not exists idx_xbrl_facts_cik_period
    on sec_raw.xbrl_facts (cik, fiscal_year, fiscal_period, statement_type, tag);

create index if not exists idx_xbrl_facts_accession
    on sec_raw.xbrl_facts (accession_number);

create index if not exists idx_xbrl_facts_statement_tag
    on sec_raw.xbrl_facts (statement_type, tag);

-- Debezium requires REPLICA IDENTITY FULL to emit complete `before` row images
-- on UPDATE and DELETE events for downstream restatement auditing and SCD2 tracking.
alter table sec_raw.companies replica identity full;
alter table sec_raw.filings replica identity full;
alter table sec_raw.xbrl_facts replica identity full;

do $$
begin
    if not exists (
        select 1
        from pg_publication
        where pubname = 'edgar_cdc_pub'
    ) then
        create publication edgar_cdc_pub for table
            sec_raw.companies
            , sec_raw.filings
            , sec_raw.xbrl_facts;
    end if;
end
$$;
