#!/bin/bash

BITCOIN_BIN="/run/media/reallystupid/bitcoin/bitcoin-32.1/bin"
DATA_DIR="/run/media/reallystupid/bitcoin/regtest"

while true; do
    clear

    echo "================================="
    echo "        Bitcoin Manager"
    echo "================================="
    echo ""
    echo "1) Start Node"
    echo "2) Stop Node"
    echo "3) Blockchain Info"
    echo "4) List Wallets"
    echo "5) Create Wallet"
    echo "6) Get New Address"
    echo "7) Wallet Balance"
    echo "8) Mine 101 Blocks"
    echo "9) View Debug Log"
    echo "0) Exit"
    echo ""

    read -p "Choice: " choice

    case $choice in

        1)
            $BITCOIN_BIN/bitcoind \
                -regtest \
                -datadir=$DATA_DIR \
                -daemon
            read -p "Press Enter..."
            ;;

        2)
            $BITCOIN_BIN/bitcoin-cli \
                -regtest \
                -datadir=$DATA_DIR \
                stop
            read -p "Press Enter..."
            ;;

        3)
            $BITCOIN_BIN/bitcoin-cli \
                -regtest \
                -datadir=$DATA_DIR \
                getblockchaininfo
            read -p "Press Enter..."
            ;;

        4)
            $BITCOIN_BIN/bitcoin-cli \
                -regtest \
                -datadir=$DATA_DIR \
                listwallets
            read -p "Press Enter..."
            ;;

        5)
            read -p "Wallet name: " wallet

            $BITCOIN_BIN/bitcoin-cli \
                -regtest \
                -datadir=$DATA_DIR \
                createwallet "$wallet"

            read -p "Press Enter..."
            ;;

        6)
            read -p "Wallet name: " wallet

            $BITCOIN_BIN/bitcoin-cli \
                -regtest \
                -datadir=$DATA_DIR \
                -rpcwallet="$wallet" \
                getnewaddress

            read -p "Press Enter..."
            ;;

        7)
            read -p "Wallet name: " wallet

            $BITCOIN_BIN/bitcoin-cli \
                -regtest \
                -datadir=$DATA_DIR \
                -rpcwallet="$wallet" \
                getbalance

            read -p "Press Enter..."
            ;;

        8)
            read -p "Wallet name: " wallet

            ADDRESS=$(
                $BITCOIN_BIN/bitcoin-cli \
                    -regtest \
                    -datadir=$DATA_DIR \
                    -rpcwallet="$wallet" \
                    getnewaddress
            )

            echo "Mining to:"
            echo "$ADDRESS"

            $BITCOIN_BIN/bitcoin-cli \
                -regtest \
                -datadir=$DATA_DIR \
                generatetoaddress 101 "$ADDRESS"

            read -p "Press Enter..."
            ;;

        9)
            tail -f \
              /run/media/reallystupid/bitcoin/regtest/regtest/debug.log
            ;;

        0)
            exit 0
            ;;

    esac

done
