package com.sample.fep.common;

/** 전문 필드 정의. type N = 숫자(앞 0 채움), AN = 문자(뒤 공백 채움). length 는 바이트 수. */
public class FieldDef {
    private String name;
    private int length;
    private String type = "AN";

    public String getName() { return name; }
    public void setName(String name) { this.name = name; }
    public int getLength() { return length; }
    public void setLength(int length) { this.length = length; }
    public String getType() { return type; }
    public void setType(String type) { this.type = type; }
}
