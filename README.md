# Cobranzas FDCCORP para Odoo 19

## Instalación y configuración

1. Incluya este directorio y los directorios de `l10n_pe_retencion` y de la variante compatible de `l10n_pe_edi` en las rutas de addons.
2. Instale **Cobranzas FDCCORP** en una copia de pruebas. Asigne los grupos **Usuario de cobranzas**, **Supervisor de cobranzas** y **Administrador de cobranzas** según las responsabilidades.
3. Entre en **Cobranzas → Configuración → Configuración general**. Seleccione la compañía y configure su responsable predeterminado y, si corresponde, recordatorios internos. El vendedor de la factura se usa si no hay un responsable predeterminado.
4. Pulse **Sincronizar Facturas** y revise la vista previa antes de ejecutar. **Todas las facturas válidas en SUNAT** incluye facturas pagadas, sin límite de fechas. La opción acotada permite trabajar por cliente, fecha o estado de pago.
5. Compare los saldos vigentes y la antigüedad por cuota con Contabilidad por compañía y moneda.

Puedes iniciar la carga desde **Sincronizar**, junto a **Actualizar** en el panel. La vista previa cuenta candidatas. Después de confirmar, Odoo verifica la aceptación y procesa hasta 100 facturas por lote en segundo plano. Puedes cerrar la ventana y consultar el avance desde **Sincronizar** mientras el trabajo esté activo o desde **Configuración → Historial de sincronización**. Los contadores distinguen facturas incorporadas, resincronizadas, omitidas y con error.

## Flujo de cobranza

La elegibilidad requiere una factura contabilizada y el documento EDI peruano enviado con su CDR aceptado. Una compañía con el modo EDI de pruebas activo queda excluida. Si la compañía pasó de pruebas a producción, revise los CDR históricos antes de la carga inicial. La validación local se hizo con la variante de Myr de `l10n_pe_edi` y constancias sintéticas. Verifique el flujo y la evidencia del proveedor configurado en su entorno antes de habilitarlo en producción.

El cron procesa cambios de EDI y conciliación y revisa periódicamente los registros. Un pago parcial ordinario con saldo pendiente vencido puede cerrar el registro operativo por traslado y abrir una derivada de la misma factura. Se usa el vencimiento final de la factura como disparador. El panel calcula por separado la antigüedad de cada cuota. Si se retira un pago total, la cobranza se reabre cuando vuelva a haber saldo. Si se desconcilia un pago de un tramo histórico, el saldo vigente se actualiza y se marca para revisión conservando los importes de cierre históricos.

**Retención y detracción** reutiliza las marcas de la factura. Los gestores registran los comprobantes o constancias y consultan las aplicaciones contables desde el menú correspondiente. El pago por el asistente de retención queda etiquetado en adelante. Las operaciones anteriores sin evidencia técnica del tipo deben revisarse antes de atribuirlas a retención. La detracción aplicada a las líneas de cuenta por cobrar 1214 se clasifica mediante la conciliación. La recepción de un documento conserva la evidencia. La aplicación contable determina el saldo. La integración con el Banco de la Nación corresponde a una fase posterior.

Los recordatorios implementados son actividades internas opcionales. La sincronización conserva una sola cobranza vigente por factura y el historial de las cobranzas cerradas.

## Pruebas

Ejecute Odoo contra una base de pruebas con `--test-tags=/custom_cobranzas_fdc --stop-after-init`. El conjunto comprueba la aceptación CDR, los traslados sucesivos, la reapertura por desconciliación, la regularización, los estados de retención y detracción y la importación de facturas pagadas mediante el asistente.

