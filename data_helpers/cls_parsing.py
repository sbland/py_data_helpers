import enum
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, fields, is_dataclass, replace
from functools import reduce
from inspect import get_annotations
from typing import Any, NamedTuple, TypeVar, get_args
from warnings import warn

import numpy as np

from data_helpers.comparisons import (
    is_base_cls,
    is_dictionary,
    is_enum,
    is_field_class,
    is_iterable,
    is_named_tuple,
    is_optional,
    is_union,
    isNamedTuple,
)
from data_helpers.dictionary_helpers import get_nested_val


def rgetattr(obj: object, attr: str | list[str], *args):
    """Get nested properties with dot notation or list of string path.

    https://stackoverflow.com/questions/31174295/getattr-and-setattr-on-nested-subobjects-chained-properties

    Properties
    ----------
    obj: object  [description]
    attr: OneOf[str, List[str]]  Either a dot notation string or list of strings
    """

    def _getattr(obj, attr):
        return (
            obj[int(attr)]
            if isinstance(obj, list)
            else obj[int(attr)]
            if type(obj).__module__ == "numpy"
            else obj.get(attr, None)
            if isinstance(obj, dict)
            else getattr(obj, attr, *args)
        )

    attr_list = (
        attr if isinstance(attr, list) else attr.split(".") if isinstance(attr, str) else [attr]
    )
    return reduce(_getattr, [obj] + attr_list)


T = TypeVar("T")


def rsetattr[T](
    obj: T,
    attr: str | list[str],
    val: Any,
    create_missing_dicts: bool = False,
    strict_types: bool = False,
    auto_parse: bool = True,
) -> T:
    """Set nested attributes with dot string path or string list

    https://stackoverflow.com/questions/31174295/getattr-and-setattr-on-nested-subobjects-chained-properties

    Properties
    ----------
    obj: object  [description]
    attr: OneOf[str, List[str]]  Either a dot notation string or list of strings
    val: Any
    create_missing_dicts: bool
        Whether to create missing dictionaries along the path.
    strict_types: bool
        Whether to enforce strict type checking.
    auto_parse: bool
        Whether to parse string values to the dataclass field type.
    """
    # obj_copy = deepcopy(obj) # deep copy takes 10 times as long!
    obj_copy = obj
    # pre - path to current location
    # post - current key
    pre, _, post = (
        [attr[0], ".", ".".join(attr[1:])]
        if isinstance(attr, list)
        else attr.rpartition(".")
        if isinstance(attr, str)
        else [None, None, attr]
    )
    if strict_types and not create_missing_dicts and pre and not hasattr(obj_copy, pre):
        raise TypeError(f"Missing attribute for {pre}")

    # target = deepcopy(rgetattr(obj, pre) if pre else obj)
    try:
        target = rgetattr(obj_copy, pre) if pre else obj_copy
        if target is None:
            raise AttributeError(f"{pre} not found")
    except AttributeError:
        if create_missing_dicts:
            new_dict = {} if not post.isnumeric() else []
            rsetattr(obj, pre, new_dict, True)
            target = rgetattr(obj_copy, pre) if pre else obj_copy
        else:
            print(f"Missing attribute for {pre}")
            raise

    if isinstance(target, list):
        index = int(post)
        if len(target) - 1 < index:
            for _ in range(len(target) - 1, index):
                target.append(None)
        target[index] = val
    elif isinstance(target, dict):
        target[post] = val
    elif is_dataclass(target):
        target_value_type = next((f.type for f in fields(target) if f.name == post), None)
        if target_value_type and not isinstance(val, target_value_type):
            should_parse = auto_parse and (strict_types or isinstance(val, str))
            if should_parse:
                val_parsed = parse_base_val(post, target_value_type, val, strict=True)
                if target_value_type is int and not isinstance(val, str) and val_parsed != val:
                    raise TypeError(f"Cannot convert {val} to int for field: {post}")
                if isinstance(val_parsed, target_value_type):
                    val = val_parsed
                else:
                    raise TypeError(
                        f"Expected type {target_value_type} for {post}, got {type(val)}"
                    )
            elif strict_types:
                raise TypeError(f"Expected type {target_value_type} for {post}, got {type(val)}")
        setattr(target, post, val)
    elif target is None:
        raise ValueError(f"{pre} is None")
    else:
        raise ValueError(f"Unrecognised Type {pre} - {target}")
    return obj_copy


def rdelattr(obj: object, attr: str | list[str]):
    """delete nested attributes with dot string path or string list

    Properties
    ----------
    obj: object  [description]
    attr: OneOf[str, List[str]]  Either a dot notation string or list of strings
    """
    # obj_copy = deepcopy(obj) # deep copy takes 10 times as long!
    obj_copy = obj
    pre, _, post = (
        [attr[0], ".", ".".join(attr[1:])]
        if isinstance(attr, list)
        else attr.rpartition(".")
        if isinstance(attr, str)
        else [None, None, attr]
    )
    # target = deepcopy(rgetattr(obj, pre) if pre else obj)
    target = rgetattr(obj_copy, pre) if pre else obj_copy
    if isinstance(target, list):
        del target[int(post)]
    elif isinstance(target, dict):
        if post in target:
            del target[post]
    elif target is None:
        return obj_copy
    else:
        setattr(target, post, None)
    return obj_copy


def parse_base_val(f, t, v, strict=False):
    # Check types
    if v is None:
        return None
    if is_union(t):
        return v
    try:
        out = t(v)
        return out
    except TypeError as e:
        if strict:
            raise TypeError(f"Failed to create {t} from {v} for field: {f}") from e
        else:
            return v
    except ValueError as e:
        if strict:
            raise TypeError(f"Failed to create {t} from {v} for field: {f}") from e
        else:
            return v


def parse_list_val(f, t, v, strict=False):
    try:
        item_type = t.__args__[0]

    except AttributeError as e:
        raise TypeError(f"field {f} has list type without meta data for element types") from e
    try:
        if strict and not isinstance(v, list):
            raise TypeError(f"{f} must be {t}")
        if type(item_type) is TypeVar:
            # Type is a custom type so we should just return the value
            return v
        if is_base_cls(item_type):
            return v
        # TODO: Can we just pass this back to parse value?
        if is_iterable(item_type):
            if v is None:
                return []
            return [parse_list_val(f, item_type, vi) for vi in v]
        if is_field_class(item_type):
            fn = get_parser(item_type.type)
            return [fn(f, item_type.type, vi, strict) for vi in v]
            # TODO: Handle field class
        if is_dataclass(item_type):
            return [dict_to_cls(vi, item_type, strict) or item_type() for vi in v]  # type: ignore
        if is_named_tuple(item_type):
            return [dict_to_cls(vi, item_type, strict) or item_type() for vi in v]
    except AttributeError:
        warn(f"Invalid type: {t}, {f}: {v}")
        raise
    return None


def parse_named_tuple_val(f, t, v, strict=False):
    # if type is a Named Tuple then we assume nested and
    # run recursive dict_to_cls
    if strict and not isinstance(v, dict):
        raise TypeError(f"{f} must be {t}")
    if is_optional(t):
        if v is None:
            return None
        t = get_args(t)[0]
    return dict_to_cls(v, t, strict) or t()


def parse_dataclass_val(f, t, v, strict=False):
    # if type is a Named Tuple then we assume nested and
    # run recursive dict_to_cls
    if strict and not isinstance(v, dict):
        raise TypeError(f"{f} must be {t}")
    if not v:
        # TODO: Check this has no unwanted side effects
        try:
            return t()
        except TypeError as e:
            if "missing" in str(e):
                # We are missing required inputs to this class
                return None
            if "object is not callable" in str(e):
                # Class is not callable
                return None
            else:
                raise
        return None
    return dict_to_cls(v, t, strict) or t()


def parse_enum_val(f, t, v, strict=False):
    """Parse a enum value."""
    if strict and v not in [e.value for e in t]:
        raise TypeError(f"{f} must be one of {[e.value for e in t]}")
    if not strict and v is None:
        return None
    try:
        return next(e for e in t if e.value == v)
    except StopIteration:
        raise TypeError(
            f"{v} is not a member of enum {t} for field {f}. Valid values are {[e.value for e in t]}"
        )


def get_optional_arg(t):
    """Makes sure t is not an Optional Union type and returns the type"""
    if is_optional(t):
        return get_args(t)[0]
    return t


def get_parser_for_optional(t) -> Callable[[str, type | Any | None, Any, bool], object]:
    """Get the function that can parse the supplied Optional type.

    Python 3.9 introduced breaking changes for type checking.
    We use get_origin if available(3.9+) else check with type(t)

    Parameters
    ----------
    t : type
        The type to be checked. E.g. int, str, list

    Returns
    -------
    function
    """
    parser = get_parser(get_optional_arg(t))

    def wrapped_parser(f, tt, v, strict=False):
        if v is None:
            return None
        return parser(f, get_optional_arg(t), v, strict)

    return wrapped_parser


def get_parser(t) -> Callable[[str, type | Any | None, Any, bool], object]:
    """Get the function that can parse the supplied type.

    Python 3.9 introduced breaking changes for type checking.
    We use get_origin if available(3.9+) else check with type(t)

    Parameters
    ----------
    t : type
        The type to be checked. E.g. int, str, list

    Returns
    -------
    function
        A function that parses values of the supplied type

    Raises
    ------
    TypeError
        Raised if the supplied type has not been implemented
    """

    if is_base_cls(t):
        return parse_base_val
    if is_iterable(t):
        return parse_list_val
    if is_optional(t):
        return get_parser_for_optional(t)
    if is_union(t):
        if (get_args(t)[1] is None) or get_args(t)[1] is type(None):
            # Assume optional
            return get_parser(get_args(t)[0])
        if not all(is_base_cls(get_optional_arg(a), True) for a in get_args(t)):
            raise ValueError(
                "Invalid Union Type: Can only parse Unions of base classes but got ", get_args(t)
            )
        return get_parser(get_args(t)[0])
    if is_field_class(t):
        return get_parser(t.type)
    if is_dataclass(t):
        return parse_dataclass_val
    if is_dictionary(t):
        return parse_dataclass_val
    if is_enum(t):
        return parse_enum_val
    if is_named_tuple(t):
        return parse_named_tuple_val

    raise TypeError(f"{t} is invalid type")


def dict_to_cls(data: dict, Cls, strict=False):
    """Parses a nested dictionary to a specific class using class attributes"""
    if not isinstance(data, dict):
        if data is None:
            return None
        raise TypeError(f"Data is invalid {type(data)}")

    cls_fields = [f for (f, t) in get_annotations(Cls).items() if f in data]
    # cls_fields = [f for (f, t) in Cls.__annotations__.items() if f in data]
    # if strict ensure that no invalid data fields
    if strict:
        invalid_data_keys = [k for k in data if k not in cls_fields]
        if len(invalid_data_keys) > 0:
            first_invalid_key = invalid_data_keys[0]
            raise ValueError(f"{first_invalid_key} must be in {Cls.__name__} fields")

    cls_field_types = [t for (f, t) in get_annotations(Cls).items() if f in data]
    # cls_field_types = [t for (f, t) in Cls.__annotations__.items() if f in data]
    data_values = [data[f] for f in cls_fields]

    new_data = {}
    # f = field; t = type; v = value
    for f, t, v in zip(cls_fields, cls_field_types, data_values):
        # TODO: If t is string then we need to import the type

        is_meta_type = is_field_class(t)
        tt = t
        if is_meta_type:
            tt = t.type

        try:
            parser = get_parser(t)
        except Exception:
            print(f"Error getting parser for field {f} of type {t} in class {Cls.__name__}")
            raise
        d = parser(f, tt, v, strict)
        new_data[f] = d
    try:
        if is_optional(Cls):
            if all(value is None for value in new_data.values()):
                return None
            else:
                Cls = get_args(Cls)[0]
        cls_out = Cls(**new_data)
    except TypeError as e:
        if "missing" in str(e):
            # We are missing required inputs to this class
            print("Missing required inputs to class", Cls.__name__)
            raise
        if "object is not callable" in str(e):
            # Class is not callable
            print("Class is not callable", Cls)
            raise
        else:
            raise
    return cls_out


def get_next_val(last_val, k):
    next_val = None
    next_val = last_val[k] if isinstance(last_val, dict) else next_val
    next_val = last_val[int(k)] if isinstance(last_val, list) else next_val
    next_val = last_val[int(k)] if isinstance(last_val, np.ndarray) else next_val
    next_val = getattr(last_val, k) if is_dataclass(last_val) else next_val
    next_val = last_val._asdict()[k] if isNamedTuple(last_val) else next_val  # type: ignore
    return next_val


def set_list_val(L, k, v):
    """functional update list helper"""
    l_new = deepcopy(L)
    l_new[k] = v
    return l_new


def set_dict_val(d, k, v):
    """functional update dict helper"""
    d_new = deepcopy(d)
    d_new[k] = v
    return d_new


def set_next_val(obj, acc):
    next_val = None
    next_val = set_dict_val(obj, acc[0], acc[1]) if isinstance(obj, dict) else next_val
    next_val = set_list_val(obj, int(acc[0]), acc[1]) if isinstance(obj, list) else next_val
    next_val = set_list_val(obj, int(acc[0]), acc[1]) if isinstance(obj, np.ndarray) else next_val
    next_val = replace(obj, **dict([acc])) if is_dataclass(obj) else next_val  # type: ignore
    next_val = obj._replace(**dict([acc])) if isNamedTuple(obj) else next_val  # type: ignore
    if next_val is None:
        raise ValueError()
    return next_val


def _replace_recursive(data_tuple: NamedTuple, location: str, value: Any) -> NamedTuple:
    """replaces a value in a tuple using a dot notation str location"""
    locations = location.split(".")

    def get_val(arr, k):
        last_val = arr[-1][1]
        next_val = get_next_val(last_val, k)
        return arr + [(k, next_val)]

    tree = reduce(get_val, locations, [("root", data_tuple)])
    tree_new = tree[:-1] + [(locations[-1], value)]
    tree_new_reversed = reversed(tree_new)
    # tree is a key value list where key

    def set_vals(acc, leaf):
        # return (leaf[0], leaf[1]._replace(**dict([acc])))
        return (leaf[0], set_next_val(leaf[1], acc))

    new_data = reduce(set_vals, tree_new_reversed)
    return new_data[1]  # type: ignore


def get_val_from_tuple(data_tuple: NamedTuple, location: str):
    """Helper class to get a nested value from a tuple
    uses get_nested_val"""
    return get_nested_val(data_tuple._asdict(), location)


def unpack(obj):
    """https://stackoverflow.com/questions/33181170/how-to-convert-a-nested-namedtuple-to-a-dict"""
    if isinstance(obj, dict):
        return {key: unpack(value) for key, value in obj.items()}
    elif isinstance(obj, list):
        return [unpack(value) for value in obj]
    elif isNamedTuple(obj):
        return {key: unpack(value) for key, value in obj._asdict().items()}
    elif isinstance(obj, tuple):
        return tuple(unpack(value) for value in obj)
    elif is_dataclass(obj):
        return unpack(asdict(obj))  # type: ignore
    elif isinstance(obj, np.ndarray):
        return unpack(obj.tolist())
    elif issubclass(type(obj), enum.Enum):
        return obj.value
    else:
        return obj


def check_types(obj):
    """Check all input types are correct. Raises Exception if not."""
    for f, f_type in get_annotations(type(obj)).items():
        actual_f_type = getattr(obj, f)
        validate_type = f_type if not is_field_class(f_type) else f_type.type
        if actual_f_type is not None and not isinstance(actual_f_type, validate_type):
            raise TypeError(f"{f} must be {validate_type} but is {actual_f_type}")
    return obj
