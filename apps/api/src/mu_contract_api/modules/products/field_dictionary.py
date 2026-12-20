from dataclasses import dataclass


@dataclass(frozen=True)
class ProductFieldDefinition:
    business_meaning: str
    source_column: str
    customer_visible: bool
    internal_only: bool
    used_for_calculation: bool
    notes: str


PRODUCT_FIELD_DEFINITIONS: tuple[ProductFieldDefinition, ...] = (
    ProductFieldDefinition("产品记录唯一标识", "RecordID", False, True, False, "稳定来源标识，用于导入去重和照片映射。"),
    ProductFieldDefinition("内部产品编号", "ItemNo", True, False, False, "系统主要产品编号。"),
    ProductFieldDefinition("客户产品编号", "CustomerItemNo", True, False, False, "客户侧产品引用。"),
    ProductFieldDefinition("客户代码", "CustomerNo", False, True, False, "来源客户代码。"),
    ProductFieldDefinition("客户简称", "CustomerShortName", False, True, False, "来源客户简称。"),
    ProductFieldDefinition("中文品名", "CHNItemName", True, False, False, "内部中文品名，可用于中文界面。"),
    ProductFieldDefinition("英文品名", "ENGItemName", True, False, False, "客户侧和英文文档候选名称。"),
    ProductFieldDefinition("中文规格", "CHNSpecification", True, False, False, "中文规格描述。"),
    ProductFieldDefinition("英文规格", "ENGSpecification", True, False, False, "客户侧规格描述。"),
    ProductFieldDefinition("材质", "Material", True, False, False, "材质字段，有空值时不展示。"),
    ProductFieldDefinition("额外材质/成分文本", "cpcz", False, True, False, "含义待确认，不用于计算。"),
    ProductFieldDefinition("条码", "Barcode", False, True, False, "条码字段。"),
    ProductFieldDefinition("合同单位", "Unit", True, False, False, "报价和合同数量单位。"),
    ProductFieldDefinition("产品类型", "ItemConstruction", False, True, False, "来源分类，例如成品。"),
    ProductFieldDefinition("海关编码", "HSCode", False, True, False, "报关编码。"),
    ProductFieldDefinition("中文报关品名", "CustomsCHNName", False, True, False, "中文报关名称。"),
    ProductFieldDefinition("英文报关品名", "CustomsENGName", False, True, False, "英文报关名称。"),
    ProductFieldDefinition("退税率", "Rebate", False, True, False, "内部税务参考。"),
    ProductFieldDefinition("包装描述", "Packing", True, False, False, "人工可读箱规说明。"),
    ProductFieldDefinition("内包装数量", "InnerCapacity", False, True, True, "结构化内包装数量。"),
    ProductFieldDefinition("外箱装量", "OuterCapacity", True, False, True, "每外箱包含的合同单位数量。"),
    ProductFieldDefinition("外箱单位", "CartonUnit", True, False, False, "箱数单位。"),
    ProductFieldDefinition("外箱长度", "OuterLength", False, True, True, "用于体积计算。"),
    ProductFieldDefinition("外箱宽度", "OuterWidth", False, True, True, "用于体积计算。"),
    ProductFieldDefinition("外箱高度", "OuterHeight", False, True, True, "用于体积计算。"),
    ProductFieldDefinition("单箱体积", "OuterVolume", True, False, True, "默认单箱体积。"),
    ProductFieldDefinition("单箱毛重", "OuterGrossWeight", True, False, True, "默认单箱毛重。"),
    ProductFieldDefinition("单箱净重", "OuterNetWeight", True, False, True, "默认单箱净重。"),
    ProductFieldDefinition("20尺柜参考装量", "Container20", False, True, False, "参考值，不是正式出货值。"),
    ProductFieldDefinition("40尺柜参考装量", "Container40", False, True, False, "参考值，不是正式出货值。"),
    ProductFieldDefinition("40高柜参考装量", "Container40HQ", False, True, False, "参考值，不是正式出货值。"),
    ProductFieldDefinition("创建时间", "Created", False, True, False, "来源记录创建时间。"),
    ProductFieldDefinition("最后修改时间", "LastModified", False, True, False, "用于增量变化判断。"),
)

REQUIRED_SOURCE_COLUMNS = {"RecordID", "ItemNo", "ENGItemName", "Packing", "OuterCapacity"}
CUSTOMER_VISIBLE_SOURCE_COLUMNS = {
    field.source_column for field in PRODUCT_FIELD_DEFINITIONS if field.customer_visible
}


def get_field_dictionary() -> tuple[ProductFieldDefinition, ...]:
    return PRODUCT_FIELD_DEFINITIONS
