#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
密钥生成工具

用于生成安全的 JWT Secret Key、前端 AES_SECRET/MD5_SALT，
以及按前端逻辑计算管理员账号的 identify
"""

import secrets
import base64
import binascii
import hashlib
import argparse


def generate_secret_key(length=64):
    """生成随机的 JWT Secret Key，返回 Base64 编码字符串"""
    return base64.b64encode(secrets.token_bytes(length)).decode('utf-8')


def generate_aes_secret(length=16):
    """生成前端 AES_SECRET，返回十六进制字符串"""
    return binascii.hexlify(secrets.token_bytes(length)).decode('utf-8')


def generate_md5_salt(length=12):
    """生成前端 MD5_SALT，返回 Base64 编码字符串"""
    return base64.b64encode(secrets.token_bytes(length)).decode('utf-8')


def generate_password_identify(password, md5_salt):
    """
    按前端登录逻辑计算密码 identify（等同于 chen_vue/src/utils/MD5.js 的 salt_identify）

    identify = md5(密码 + MD5_SALT)，必须用当前实际生效的 MD5_SALT 计算，
    否则前端登录时算出的值和这里不一致，会导致登录失败。
    """
    return hashlib.md5((password + md5_salt).encode('utf-8')).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Central-Server 密钥生成工具")
    parser.add_argument("--password", default="123456", help="管理员账号密码，默认 123456")
    args = parser.parse_args()

    jwt_secret = generate_secret_key(64)
    aes_secret = generate_aes_secret(16)
    md5_salt = generate_md5_salt(12)
    identify = generate_password_identify(args.password, md5_salt)

    print(f'jwt_secret_key = "{jwt_secret}"')
    print("↑ 填入 central-server/config.py 的 jwt_secret_key")
    print()
    print(f'aes_secret = "{aes_secret}"')
    print("↑ 填入 central-server/config.py 的 aes_secret")
    print()
    print(f'AES_SECRET: \'"{aes_secret}"\',')
    print(f'MD5_SALT: \'"{md5_salt}"\'')
    print("↑ 填入 chen_vue/config/prod.env.js 和 config/dev.env.js 的 AES_SECRET、MD5_SALT")
    print()
    print("INSERT INTO users (username, identify, subname, phone, mail, rid, update_time, last_login) VALUES")
    print(f"('admin', '{identify}', '系统管理员', '', 'admin@example.com', 'system', UNIX_TIMESTAMP(), '0');")
