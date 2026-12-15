INSERT INTO hr_shift VALUES ('MORNING','06:00','14:00',7),('EVENING','14:00','22:00',7);
INSERT INTO hr_skill VALUES ('RECEIVING'),('FORKLIFT'),('PICKING'),('PACKING'),('LOADING'),('QC'),('RETURNS'),('COUNTING'),('SUPERVISION');
INSERT INTO hr_min_headcount SELECT s.shift_code, m.skill, m.n FROM hr_shift s,
  (SELECT 'RECEIVING' skill,1 n UNION SELECT 'FORKLIFT',1 UNION SELECT 'PICKING',2 UNION SELECT 'PACKING',1 UNION SELECT 'SUPERVISION',1) m;
INSERT INTO wms_warehouse VALUES ('WH-01','Main Warehouse',1),('WH-02','WH-02 Satellite Store',0);
INSERT INTO wms_zone_type VALUES ('PICK',1,'AVAILABLE'),('RESERVE',1,'AVAILABLE'),('STAGING',0,'STAGED'),('QUARANTINE',0,'QUARANTINED'),
  ('DAMAGED',0,'DAMAGED'),('RETURNS',0,'RETURN_PENDING'),('DISCREPANCY',0,'HOLD'),('DOCK',0,'NONE');
INSERT INTO task_type_ref VALUES
 ('UNLOADING_RECEIPT','RECEIVING','units',150),('PUTAWAY','FORKLIFT','units',80),('REPLENISH','FORKLIFT','units',100),
 ('PICK','PICKING','units',60),('PACK_VERIFY','PACKING','orders',20),('LOADING','LOADING','orders',10),
 ('CYCLE_COUNT','COUNTING','bins',30),('QUALITY_INSPECTION','QC','batches',4),('RETURN_INSPECTION','RETURNS','units',40);
INSERT INTO sys_setting VALUES
 ('timezone','Asia/Kolkata',NULL),('op_start','06:00',NULL),('op_end','22:00',NULL),('near_full_pct','85','D7'),
 ('ageing_days','60','D7'),('slow_days','14','D7'),('near_expiry_days','30','D7'),('order_risk_hours','4','D7'),
 ('recount_pct','10','D20'),('warn_util_pct','85','INS-09'),('slot_step_min','30','B7'),('slot_min_min','30',NULL),
 ('slot_max_min','120',NULL),('ops_manager_contact','OPS-01','ACT-30 default'),('clock_override','','demo only, empty = real clock');
INSERT INTO sys_counter(prefix) VALUES ('TSK'),('TKT'),('ADJ'),('QDR'),('TRF'),('COV'),('APT'),('DSP'),('HOV'),('DSC'),
 ('MSG'),('MOV'),('CNT'),('RPR'),('PRV'),('AUD'),('SO'),('PO'),('DLV'),('RTN');
