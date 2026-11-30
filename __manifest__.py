{
    "name": "Cobranzas FDCCORP",
    "version": "19.0.1.1.0",
    "author": "FDCCORP",
    "license": "LGPL-3",
    "depends": ["account", "account_debit_note", "mail", "web", "l10n_pe_retencion"],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/cobranza.xml",
        "views/cobranza.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "custom_cobranzas_fdc/static/src/dashboard/dashboard.js",
            "custom_cobranzas_fdc/static/src/dashboard/dashboard.xml",
            "custom_cobranzas_fdc/static/src/dashboard/dashboard.scss",
        ],
    },
    "application": True,
}
