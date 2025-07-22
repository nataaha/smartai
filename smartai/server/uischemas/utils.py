
from enum import Enum
from itertools import product
from typing import Any, Callable, Dict, ForwardRef, List, Optional, Union
from beanie import PydanticObjectId as ObjectId
from odmantic import ObjectId
from pydantic import BaseModel, Field
from smartai.auth.userModel import User


class UserGroupAccess(BaseModel):
    code: Optional[str] = None
    name: Optional[str] = None
    id: str

    """
    * Represents a condition to be evaluated.
    """
class Condition(BaseModel):
    """
     * The type of condition.
    """
    type: Optional[str] = None
    
    class Config:
        frozen = False
        
    """
        The different rule effects.
    """
class RuleEffect(Enum):
    """
     * Effect that hides the associated element.
    """
    HIDE = 'HIDE'
    """
     * Effect that shows the associated element.
    """
    SHOW = 'SHOW'
    """
     * Effect that enables the associated element.
    """
    ENABLE = 'ENABLE'
    """
     * Effect that disables the associated element.
    """
    DISABLE = 'DISABLE'


"""
A rule that may be attached to any UI schema element.
"""
class Rule(BaseModel):
    """
     * The effect of the rule
    """
    effect: RuleEffect
  
    """
     * The condition of the rule that must evaluate to true in order
     * to trigger the effect.
    """
    condition: Condition
  

"""
 * Common base interface for any UI schema element.
"""
class UISchemaElement(BaseModel):
    """
     * The type of this UI schema element.
    """
    type: str = Field(default='VerticalLayout')
  
    """
     * An optional rule.
    """
    rule: Optional[Rule] =None
  
    """
     * Any additional options.
    """
    options: Optional[Dict[str,Any]] = Field(default_factory=dict)
    
    class Config:
        arbitrary_types_allowed = True

UISchemaPageElement = ForwardRef('UISchemaPageElement')  
"""
    Page UI Schema
"""
class UISchemaPageElement(BaseModel):
    id: Optional[Union[ObjectId,str, int]] = Field(None)
    """
     * The type of this UI schema Page element.
    """
    type: str = None
    title: Optional[str] = None
    label: Optional[str] = None
    action: Optional[str] = None
    appName: str = None
    appId: str = None 
    description: Optional[str] = None
    version: Optional[str] = None
    href: Optional[str] = None
    icon: Optional[str] = None
    isMenu: Optional[bool] = False
    enabled: Optional[bool] = False
    access: Optional[Dict[str,Any]] = Field(default_factory=dict)
    path: Optional[str] = None
    """
     * Any additional options.
    """
    options: Optional[Dict[str,Any]] = Field(default_factory=dict)
    uischema: UISchemaElement =  Field(default_factory=dict)
    schema: Optional[str] = Field(default="add")
    subMenu: Optional[List[UISchemaPageElement]] = []
    class Config:
        arbitrary_types_allowed = True

UISchemaPageElement.model_rebuild(_parent_namespace_depth=30)

Layout = ForwardRef('Layout')
"""
* Represents a layout element which can order its children
* in a specific way.
"""
class Layout(UISchemaElement):
    """
     * The child elements of this layout.
    """
    elements: List[Union[UISchemaElement, Layout]] = Field(default_factory=list)
    
    class Config:
        arbitrary_types_allowed = True
    
Layout.model_rebuild(_parent_namespace_depth=30)    

IterateCallback = Callable[[Union[UISchemaElement, Layout]], Union[UISchemaElement, Layout]]

def is_layout(uischema: Union[UISchemaElement, Layout]) -> bool:
    return True if 'elements' in uischema else False

def set_readonly_property_value(value: bool) -> IterateCallback:
    def callback(child: Union[UISchemaElement, Layout]) -> Union[UISchemaElement, Layout]:
        if 'options' not in child.model_fields_set:
            child['options'] = {}
        child['options']['readonly'] = value
        return child
    return callback
    
def iterate_schema(uischema: Union[UISchemaElement, Layout], to_apply: IterateCallback) -> Union[UISchemaElement, Layout]:
    if not uischema:
        return uischema
    
    if is_layout(uischema):
        for child in uischema.get('elements'):
            iterate_schema(child, to_apply)
        return uischema
    
    return to_apply(uischema)

def set_readonly(uischema: Union[UISchemaElement, Layout]) -> None:
    iterate_schema(uischema, set_readonly_property_value(True))

def unset_readonly(uischema: Union[UISchemaElement, Layout]) -> None:
    iterate_schema(uischema, set_readonly_property_value(False))

def has_access_rule(uischema: Union[UISchemaElement, Layout], type: str = 'canView') -> bool:
    if uischema.get('options') and uischema.get('options').get('access') and type != 'source':
        return type in uischema.get('options')['access']
    return False

def evaluate_access(uischema: Union[UISchemaElement, Layout], user_groups: List[Any], type: str = 'canView') -> bool:
    """Evaluate if the user has access to the UISchemaElement based on their groups and the specified type."""
    if has_access_rule(uischema, type) and isinstance(uischema.get('options').get('access', {}).get(type, []), list):
        return any(acc['code'] in user_groups for acc in uischema.get('options')['access'][type])
    return False

def evaluate_access_group(uischema_access: List[dict] = [], user_groups: Optional[List[str]] = None, app: Optional[str] = "demo") -> bool:
    if not user_groups:
        user_groups = []
    access_groups = [ug.lower() for ug in user_groups]
    access_uischema_groups = [f"{app}/{acc.get('code').lower()}" for acc in uischema_access]
    #check_permission = [f"{app}/{acc.get('code').lower()}" in [ug.lower() for ug in user_groups] for acc in uischema_access]
    check_permission = any([(ag,aug,ag == aug) for (ag,aug) in product(access_groups,access_uischema_groups)])
    return check_permission

def set_property_value(value: bool, property: str = 'readonly') -> IterateCallback:
    def callback(child: Union[UISchemaElement, Layout]) -> Union[UISchemaElement, Layout]:
        if child and child.get('options'):
            child['options'] = {
                **(child.get('options') or {}),
                property: value
            }
        return child
    return callback

def apply_access(uischema: Union[UISchemaElement, Layout], user: User = None, user_groups: Optional[List[str]] = None) -> Optional[Union[UISchemaElement, Layout]]:
    if not uischema:
        return None
    
    options = uischema.get('options', {})
    access_rules = options.get('access', {})
    
    if access_rules:
        updated_options = {**options}
        access_results = {}
        
        for access_rule, value in access_rules.items():
            if not isinstance(value, bool) and access_rule != 'source' and user:
                try:
                    granted = evaluate_access_group(value, user_groups=user_groups or [], app=user.owner)
                except Exception as e:
                    granted = False  # Log exception if needed
                access_results[access_rule] = granted
        is_accessible = any(access_results.values())

        if not is_accessible:
            return None
        
        updated_options.update(access_results)
        updated_options.pop('access', None)
        uischema['options'] = updated_options

    return uischema
"""
 * Add to UI schemas access to options
 * @param userGroups 
 * @returns 
"""
def set_access_property_value(uischema: Optional[UISchemaElement] = None, user: Optional[User] = None, user_groups: Optional[List[str]]=None) -> Optional[UISchemaElement]:
    if not uischema or not isinstance(uischema, dict):
        return {}

    is_accessible_layout = apply_access(uischema=uischema, user=user, user_groups=user_groups)
    if not is_accessible_layout:
        return None

   
    # Process layout recursively
    if is_layout(uischema):
        uischema['elements'] = [
            child_result 
            for child in uischema.get('elements', []) 
            if (child_result := set_access_property_value(child, user=user, user_groups=user_groups)) is not None
        ]
        return is_accessible_layout
    
    return is_accessible_layout


"""
 * Set access for UIschema by User Groups
 * @param uischema 
 * @param userGroups
 * @returns 
"""
def set_access(uischema: UISchemaElement = UISchemaElement(), user: User =None,  user_groups: Optional[List[str]] = None) -> UISchemaElement:
    return set_access_property_value(uischema, user=user, user_groups=user_groups)

"""
 * Filter the accessible menu items by user
"""
def set_menu_access(page: UISchemaPageElement = UISchemaPageElement(), user: User = None, user_groups: Optional[List[str]] = None) -> UISchemaPageElement:    
    if page and page.get('access'):
        if 'canView' in page.get('access'):
            granted = evaluate_access_group(uischema_access=page.get('access')['canView'], app=user.owner, user_groups=user_groups)
            page['enabled'] = granted
        if 'canUpdate' in page.get('access'):
            can_update = evaluate_access_group(uischema_access=page.get('access')['canUpdate'], app=user.owner, user_groups=user_groups)
            page['canUpdate'] = can_update
        if 'canUpdate' in page.get('access'):
            can_create = evaluate_access_group(uischema_access=page.get('access')['canCreate'], app=user.owner, user_groups=user_groups)
            page['canCreate'] = can_create
    else:
        page['enabled'] = False
    
    return page

def process_result_data(data: Optional[List[dict]], user: User, permissions: List[dict]) -> List[dict]:
    if not data:
        return []
    
    return [
        {
            **set_menu_access(page=d, user=user, user_groups=user.groups),  
            'uischema': set_access(uischema=d.get('uischema'), user=user, user_groups=user.groups)
        }
        for d in data
    ]
